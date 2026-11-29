"""Órdenes por chat o voz («Paga 200 dólares a mi cuenta del BCP»): lo puro, sin red ni registro.

Una ORDEN es un pedido puntual y en imperativo («Paga…», «Mándale…», «Transfiere…»). Un PLAN habla de lo que se hace
cada mes o de lo que se hará («Pago el alquiler el 5…») y sigue su camino de siempre (borrador del plan). Aquí viven la
puerta que las distingue sin modelo, la lectura de monedas y la detección de números de cuenta: lo que un modelo
no puede decidir por nosotros.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Literal

ORDER_CURRENCIES = ("USD", "PEN", "ARS")
ORDER_DEDUPE_WINDOW = timedelta(minutes=10)    # la misma orden (destino y monto) no se arma dos veces mientras espera OK
MAX_ORDER_MINOR = 10_000_000_000      # el mismo techo que un monto de plan (100 millones de unidades)
ORDER_MARK = "order"      # marca de un pedido en el registro: `plans.llm_outcome` del plan de una sola intención


def fold(text: str) -> str:
    """Minúsculas y sin tildes (misma longitud en lo que importa: sirve para buscar palabras)."""
    return "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch))


# ----------------------------------------------------------------------------- orden o plan
_IMPERATIVES = ("pasa", "pasame", "cambia", "cambiame", "convierte", "convierteme", "paga", "pagale", "pagales", "pagame", "manda", "mandale", "mandales", "transfiere", "transfierele",
                "transfieres", "envia", "enviale", "enviales", "deposita", "depositale", "gira", "girale", "abona",
                "abonale", "pasale", "remesa", "remitele", "cancela", "liquida", "transfiereme")
_WANTS = re.compile(
    r"^(?:quiero|necesito|tengo que|debo|puedes|podrias|me ayudas a|ayudame a|hay que|toca|vamos a)\s+"
    r"(?:que\s+(?:le\s+)?)?(?:pagar|pagues|pagarle|mandar|mandes|mandarle|transferir|transfieras|transferirle|enviar|"
    r"envies|enviarle|depositar|depositarle|abonar|girar)\b")
_FILLER = re.compile(r"^(?:(?:elo|oye|hola|porfa|por favor|ya|ahora|ahorita|entonces|bueno|listo|dale)\b[\s,;:.!¡¿]*)+")
_RECURRING = re.compile(
    r"\b(?:cada\s+(?:mes|semana|quincena|lunes|martes|miercoles|jueves|viernes|sabado|domingo|dia)|todos?\s+los\s+"
    r"(?:meses|dias|lunes|martes|miercoles|jueves|viernes)|todas\s+las\s+semanas|mensual(?:mente)?|semanal(?:mente)?|"
    r"al\s+mes|cuando\s+(?:cobre|me\s+paguen|entre|llegue)|siempre\s+que|cada\s+corte|en\s+cada\s+corte)\b")


def looks_like_order(text: str) -> bool:
    """¿Parece un pedido puntual en imperativo? Es solo la puerta: decide si vale la pena preguntarle al modelo.

    «Pago el alquiler el 5» (primera persona, presente) no pasa; «Paga 200 dólares…» sí. Un pedido que se repite
    («cada mes») es un plan."""
    folded = fold(text).strip()
    body = _FILLER.sub("", folded).lstrip(" ¡¿")
    if not body or _RECURRING.search(body):
        return False
    first = re.match(r"[a-z]+", body)
    return bool(first and first.group(0) in _IMPERATIVES) or bool(_WANTS.match(body))


# ----------------------------------------------------------------------------- cambio de moneda (USDT <-> soles)
SWAP_MAX_DECIMALS = 2


@dataclass(frozen=True)
class SwapRequest:
    """«Pasa 1 USDT a soles»: `currency` es la moneda en que viene el monto (`USDT` o `PERt`, los soles de belo)."""

    amount: Decimal
    currency: Literal["USDT", "PERt"]


_SWAP_VERB = r"(?:pasa|pasame|cambia|cambiame|convierte|convierteme)"
_DIGITAL_USD = r"(?:usdt|dolar(?:es)?(?:\s+digital(?:es)?)?|usd)"
_SOLES = r"(?:soles|sol|pert|pen)"
_SWAP_AMOUNT = r"(?:(?P<word>un|una|uno)|(?P<num>\d+(?:[.,]\d+)*))"
_SWAP = re.compile(
    rf"^(?:(?:elo|oye|hola|porfa|por favor|ya|ahora)\b[\s,;:.!¡¿]*)*{_SWAP_VERB}\s+(?:me\s+)?{_SWAP_AMOUNT}\s*"
    rf"(?P<from>{_DIGITAL_USD}|{_SOLES})\s+(?:a|en|por)\s+(?P<to>{_DIGITAL_USD}|{_SOLES})"
    rf"(?:\s+(?:porfa|por favor|gracias))?[\s.!¡¿]*$")


def _plain_number(raw: str) -> str | None:
    """«1,000», «1.000» y «1.000.000» son miles; «0,5» y «2.50» son decimales; «1,000.50» y «1.000,50» son miles con decimales.
    Un número con separadores que no es nada de eso («1.2.3», «1,5,5») no se lee. Se decide aquí, en código."""
    if re.fullmatch(r"\d+", raw):
        return raw
    if re.fullmatch(r"\d+[.,]\d{1,2}", raw):
        return raw.replace(",", ".")
    if re.fullmatch(r"[1-9]\d{0,2}(?:[.,]\d{3})+", raw):
        return re.sub(r"[.,]", "", raw)
    m = re.fullmatch(r"([1-9]\d{0,2}(?:[.,]\d{3})+)[.,](\d{1,2})", raw)
    return re.sub(r"[.,]", "", m.group(1)) + "." + m.group(2) if m else None


def parse_swap_order(text: str) -> SwapRequest | None:
    """Lee SOLO el cambio entre dólares digitales (USDT) y soles, en cualquiera de las dos direcciones. No usa al modelo: el
    monto y las monedas son lo que la persona escribió, o no es un cambio. Cualquier otra moneda, o un monto con más de dos
    decimales, no es un cambio y sigue su camino de siempre."""
    folded = " ".join(fold(text).split())
    m = _SWAP.match(folded)
    if m is None:
        return None
    raw = "1" if m.group("word") else _plain_number(m.group("num"))
    if raw is None:
        return None
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        return None
    if amount <= 0 or amount != amount.quantize(Decimal(1).scaleb(-SWAP_MAX_DECIMALS)) or amount >= Decimal(10) ** 9:
        return None
    give = "soles" if re.fullmatch(_SOLES, m.group("from")) else "usdt"
    get = "soles" if re.fullmatch(_SOLES, m.group("to")) else "usdt"
    if give == get:
        return None
    return SwapRequest(amount, "USDT" if give == "usdt" else "PERt")


# ----------------------------------------------------------------------------- monedas
_CURRENCY_WORDS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:dolar|dolares|usd|us\$|dolarcitos)\b|us\$"), "USD"),
    (re.compile(r"\b(?:sol|soles|pen)\b|\bs/\.?(?=\s*\d)|(?<=\d)\s*s/"), "PEN"),
    (re.compile(r"\b(?:peso|pesos|ars)\b"), "ARS"),
)
_OTHER_PESO = re.compile(r"\bpesos?\s+(?:mexican\w*|chilen\w*|colombian\w*|uruguay\w*|dominican\w*|cuban\w*|filipin\w*)")


def currencies_in(text: str) -> tuple[set[str], bool]:
    """(monedas que el texto dice, ¿habla de pesos de otro país?). Un `$` suelto no cuenta: puede ser de cualquiera."""
    folded = fold(text)
    found = {code for pattern, code in _CURRENCY_WORDS if pattern.search(folded)}
    other = bool(_OTHER_PESO.search(folded))
    if other:
        found.discard("ARS")
    return found, other


# ----------------------------------------------------------------------------- números de cuenta
_DIGIT_RUN = re.compile(r"(?<![\w.,])\+?\d(?:[ \-]?\d){7,}(?![\w])")
_IBAN = re.compile(r"\b[a-z]{2}\d{2}(?:[ ]?[a-z0-9]){10,30}\b")
_HANDLE = re.compile(r"(?<![\w.])@[a-z0-9_.]{3,}|\b[a-z0-9_.+-]+@[a-z0-9-]+\.[a-z.]{2,}\b")


def account_numbers_in(text: str) -> list[str]:
    """Identificadores de cuenta que el texto trae: corridas de 8 o más cifras (CBU, CCI, teléfonos), IBAN, `@usuario` o
    correo. Devuelve cada uno normalizado (sin espacios ni guiones), para compararlo con las cuentas registradas."""
    folded = fold(text)
    out: list[str] = []
    for pattern in (_DIGIT_RUN, _IBAN, _HANDLE):
        for m in pattern.finditer(folded):
            out.append(re.sub(r"[\s\-+]", "", m.group(0)).lstrip("@"))
    return out


# ----------------------------------------------------------------------------- lo que cruza hacia el registro
@dataclass(frozen=True)
class OrderRequest:
    """Una orden ya leída y resuelta: un destino registrado, un monto en la moneda en que se paga y su propósito."""

    destination_id: str
    pay_amount_minor: int
    pay_currency: str
    purpose: str | None = None


@dataclass(frozen=True)
class OrderPlacement:
    """Qué pasó al registrar la orden. `needs_approval`: espera el OK (web o Telegram); `proposed`: cuenta propia con
    belo real, solo propuesta; `blocked`: el guardián la frenó (`code` dice por qué); `refused`: un tope o un freno de la transferencia por belo la detuvo
    antes de crear nada; `quote_unavailable`: belo no cotizó y no se creó nada; `duplicate`: ya había una igual esperando OK (`intent_id` y
    `approval_id` son los de esa); el resto no llegó a crear nada."""

    outcome: Literal["needs_approval", "proposed", "blocked", "duplicate", "no_mandate", "no_rate", "invalid",
                     "refused", "quote_unavailable", "swap_off"]
    intent_id: str | None = None
    approval_id: str | None = None
    code: str | None = None
    text: str | None = None       # con una transferencia por belo: por qué se frenó, no se pudo cotizar o queda como propuesta
