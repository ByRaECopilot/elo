"""Qué números dijo realmente una persona en un texto libre.

Sirve para anclar lo que devuelve el modelo: un monto, un porcentaje o un día que no sale del texto no se acepta.
Entiende cifras («2.000», «25,5»), cifras con multiplicador («80 mil», «2k», «1,5 millones») y números en palabras
(«ochenta mil», «mil quinientos», «cien»). Los porcentajes añaden fracciones habladas («la mitad»).
El resultado son enteros en unidades (sin centavos): es lo que el borrador del plan trae.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .expenses import _fold, _number, amounts_in

_UNITS = {
    "cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
    "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "dieciseis": 16, "diecisiete": 17, "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiun": 21,
    "veintiuno": 21, "veintiuna": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24, "veinticinco": 25,
    "veintiseis": 26, "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
}
_TENS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90}
_HUNDREDS = {"cien": 100, "ciento": 100, "doscientos": 200, "doscientas": 200, "trescientos": 300,
             "trescientas": 300, "cuatrocientos": 400, "cuatrocientas": 400, "quinientos": 500, "quinientas": 500,
             "seiscientos": 600, "seiscientas": 600, "setecientos": 700, "setecientas": 700, "ochocientos": 800,
             "ochocientas": 800, "novecientos": 900, "novecientas": 900}
_FRACTIONS = {"mitad": 50, "tercio": 33, "tercera": 33, "cuarto": 25, "cuarta": 25, "quinta": 20, "decima": 10,
              "totalidad": 100}
_MULTIPLIER = re.compile(r"(?P<num>\d[\d.,]*)\s*(?P<mult>mil\b|k\b|millon(?:es)?\b|mm\b)")
_DIGITS = re.compile(r"\d[\d.,]*")
_WORD = re.compile(r"[a-z]+")
_LIMIT = 1_000_000_000


def _words_values(folded: str) -> set[int]:
    """Valores de las secuencias de palabras numéricas («ochenta y cinco mil» -> 85000)."""
    tokens = _WORD.findall(folded)
    out: set[int] = set()
    total = current = 0
    active = False

    def flush() -> None:
        nonlocal total, current, active
        if active:
            out.add(total + current)
        total = current = 0
        active = False

    for tok in tokens:
        if tok in _UNITS:
            current += _UNITS[tok]
        elif tok in _TENS:
            current += _TENS[tok]
        elif tok in _HUNDREDS:
            current += _HUNDREDS[tok]
        elif tok == "y" and active:
            continue
        elif tok == "mil":
            total += (current or 1) * 1000
            current = 0
        elif tok in ("millon", "millones"):
            total += (current or 1) * 1_000_000
            current = 0
        else:
            flush()
            continue
        active = True
        # cada palabra suelta también vale por sí misma («veinte» dentro de «a veinte soles de»)
        out.add(total + current)
    flush()
    return out


def numbers_in(text: str) -> set[int]:
    """Enteros (en unidades) que el texto dice con cifras o con palabras."""
    folded = _fold(text)
    out: set[int] = set()
    for minor, _ in amounts_in(text):
        out.add(minor // 100)
        out.add(-(-minor // 100))        # techo: «25,5» sostiene 25 y 26
    for m in _DIGITS.finditer(folded):
        value = _number(m.group(0))
        if value is not None and value >= 0:
            out.add(int(value))
    for m in _MULTIPLIER.finditer(folded):
        base = _number(m.group("num"))
        if base is None:
            continue
        mult = {"mil": 1000, "k": 1000}.get(m.group("mult"), 1_000_000)
        out.add(int(base * Decimal(mult)))
    out |= _words_values(folded)
    return {n for n in out if 0 <= n < _LIMIT}


def percents_in(text: str) -> set[int]:
    """Porcentajes que el texto sostiene: cualquier número entero hasta 100 o una fracción hablada («la mitad»)."""
    folded = _fold(text)
    out = {n for n in numbers_in(text) if 0 <= n <= 100}
    for word in _WORD.findall(folded):
        if word in _FRACTIONS:
            out.add(_FRACTIONS[word])
    if re.search(r"\btercio\b|\btercera parte\b", folded):
        out.add(34)
    return out
