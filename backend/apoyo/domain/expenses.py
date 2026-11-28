"""Gastos: lo que la persona paga con belo (movimientos de salida de su cuenta) y que el agente categoriza.

Un gasto no mueve dinero ni pasa por la política; solo se resta de «Libre» en Tu mes. La categoría sale de reglas por
comercio (sin red); el modelo es el respaldo y su salida se valida contra la misma lista cerrada. Lo que la persona
escribe a mano («gasté 25 en taxi») se lee solo para asociarlo a un movimiento que ya existe: nunca crea un gasto.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

CATEGORIES: tuple[str, ...] = ("food", "transport", "housing", "services", "health", "leisure", "shopping",
                               "education", "other")
CATEGORY_LABELS: dict[str, str] = {
    "food": "Comida", "transport": "Transporte", "housing": "Hogar", "services": "Servicios", "health": "Salud",
    "leisure": "Ocio", "shopping": "Compras", "education": "Educación", "other": "Otros",
}
EXPENSE_CURRENCIES: tuple[str, ...] = ("PEN", "USD", "ARS")
DEFAULT_EXPENSE_CURRENCY = "PEN"          # la persona de la demo gasta en soles
MAX_EXPENSE_MINOR = 100_000_000           # 1.000.000 en la moneda del gasto: más es un error de tipeo
MAX_NOTE = 60
Categorizer = Literal["llm", "rules", "user"]


@dataclass(frozen=True)
class ExpenseClaim:
    """Lo que la persona dijo haber gastado: sirve para encontrar el movimiento real, no para registrar nada."""

    amount_minor: int
    currency: str
    category: str
    note: str | None
    source: Literal["llm", "rules"] = "rules"


def is_doubtful(category: str, categorized_by: str) -> bool:
    """Una categoría «Otros» que nadie eligió es una duda: el agente pregunta, no la da por buena."""
    return category == "other" and categorized_by != "user"


def clean_note(text: str | None) -> str | None:
    """Nota corta de una línea; sin controles. Vacía -> None."""
    if text is None:
        return None
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return flat[:MAX_NOTE].strip() or None


def to_minor(value: Decimal) -> int | None:
    """Unidades (2 decimales, mitad hacia arriba) -> unidad menor; None si no es un monto admisible."""
    try:
        minor = int((value * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None
    return minor if 0 < minor <= MAX_EXPENSE_MINOR else None


def _fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch))


# ----------------------------------------------------------------------------- categorías por palabras
_KEYWORDS: dict[str, tuple[str, ...]] = {
    "food": ("comida", "almuerzo", "cena", "desayuno", "restaurante", "cafe", "menu", "pizza", "supermercado",
             "mercado", "bodega", "pollo", "hamburguesa", "snack", "delivery", "panaderia", "comi", "lonche",
             "plaza vea", "wong", "tottus", "vivanda", "rappi", "pedidosya", "starbucks", "kfc", "mcdonalds",
             "bembos", "norkys", "tambo", "makro"),
    "transport": ("taxi", "uber", "cabify", "bus", "micro", "combi", "pasaje", "gasolina", "combustible", "nafta",
                  "peaje", "estacionamiento", "metro", "tren", "mototaxi", "didi", "indrive", "movilidad", "primax", "repsol",
                  "grifo"),
    "housing": ("alquiler", "hogar", "mueble", "ferreteria", "limpieza", "reparacion", "casa", "departamento"),
    "services": ("luz", "agua", "gas", "internet", "celular", "telefono", "recibo", "suscripcion", "netflix",
                 "spotify", "seguro", "servicio", "claro", "movistar", "entel", "bitel", "sedapal", "enel",
                 "luz del sur"),
    "health": ("farmacia", "medicina", "doctor", "medico", "consulta", "dentista", "clinica", "hospital",
               "pastilla", "salud", "analisis", "gimnasio", "inkafarma", "mifarma", "botica", "bodytech"),
    "leisure": ("cine", "bar", "trago", "cerveza", "fiesta", "concierto", "juego", "viaje", "paseo", "entrada",
                "salida", "disco", "cinemark", "cineplanet", "teleticket"),
    "shopping": ("ropa", "zapatillas", "zapatos", "tienda", "regalo", "amazon", "polo", "compras", "falabella", "ripley", "oechsle", "mercadolibre",
                 "shein", "zara"),
    "education": ("curso", "libro", "universidad", "facultad", "colegio", "clase", "matricula", "taller", "utiles", "udemy", "coursera"),
}


def guess_category(text: str | None) -> str:
    """Primera categoría cuya palabra (o comercio) aparece en el texto; sin coincidencia, «other»."""
    tokens = re.findall(r"[a-z0-9]+", _fold(text or ""))
    padded = f" {' '.join(tokens)} "
    for category, words in _KEYWORDS.items():
        for word in words:
            if " " in word:
                if f" {word} " in padded:
                    return category
            elif any(tok == word or (len(word) >= 5 and tok.startswith(word)) for tok in tokens):
                return category
    return "other"


# ----------------------------------------------------------------------------- montos en texto libre
_AMOUNT = re.compile(
    r"(?P<pre>s/\.?|us\$|\$)?\s*(?P<num>\d[\d.,]*)\s*(?P<post>soles|sol|pen|d[oó]lares|d[oó]lar|usd|pesos|ars)?(?![\w])",
    re.IGNORECASE)
_PRE = {"s/": "PEN", "s/.": "PEN", "us$": "USD", "$": "USD"}
_POST = {"soles": "PEN", "sol": "PEN", "pen": "PEN", "dolares": "USD", "dolar": "USD", "usd": "USD",
         "pesos": "ARS", "ars": "ARS"}
_SPENT = re.compile(r"\b(gaste|gastamos|pague|pagamos|compre|compramos|me costo|me salio|me cobraron)\b")
_PLANISH = re.compile(r"cada mes|todos los meses|mensual|al mes|reserva|colchon|tope|ahorr|apoy|cobro|ingreso|\bplan\b|corte")
_NOTE = re.compile(r"\b(?:en|de|para|por)\s+(?P<note>[^.,;!?\n]{2,})")


def _number(token: str) -> Decimal | None:
    """«25», «25,50», «25.5», «1.200», «1.200,50», «1,200.50»."""
    token = token.rstrip(".,")
    if not token:
        return None
    dots, commas = token.count("."), token.count(",")
    if dots and commas:
        decimal_sep = "." if token.rfind(".") > token.rfind(",") else ","
        thousands = "," if decimal_sep == "." else "."
        token = token.replace(thousands, "").replace(decimal_sep, ".")
    elif dots + commas:
        sep = "." if dots else ","
        parts = token.split(sep)
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3):
            token = "".join(parts)
        else:
            token = token.replace(sep, ".")
    try:
        return Decimal(token)
    except InvalidOperation:
        return None


def amounts_in(text: str) -> list[tuple[int, str | None]]:
    """(monto en unidad menor, moneda si el texto la dice) de cada cifra del texto, en orden."""
    out: list[tuple[int, str | None]] = []
    for m in _AMOUNT.finditer(_fold(text)):
        value = _number(m.group("num"))
        minor = to_minor(value) if value is not None else None
        if minor is None:
            continue
        currency = _PRE.get(_fold(m.group("pre") or "")) or _POST.get(_fold(m.group("post") or ""))
        out.append((minor, currency))
    return out


def looks_like_plan(text: str) -> bool:
    return bool(_PLANISH.search(_fold(text)))


def heuristic_claim(text: str) -> ExpenseClaim | None:
    """Gasto contado con claridad: verbo de gasto en pasado y una sola cifra (o una sola con moneda). Nada ambiguo."""
    folded = _fold(text)
    if not _SPENT.search(folded) or looks_like_plan(text):
        return None
    found = amounts_in(text)
    marked = [a for a in found if a[1]]
    pick = marked[0] if len(marked) == 1 else (found[0] if len(found) == 1 else None)
    if pick is None:
        return None
    note = None
    m = _NOTE.search(_AMOUNT.sub(" ", text))
    if m:
        note = clean_note(m.group("note"))
    return ExpenseClaim(pick[0], pick[1] or DEFAULT_EXPENSE_CURRENCY, guess_category(note or text), note, "rules")
