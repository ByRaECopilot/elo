"""Normaliza lo que devuelve el MCP de belo (solo lectura) a la forma que consume el panel.

Los montos llegan como strings decimales y NUNCA pasan por float: se validan con `Decimal` y salen como string.
La forma exacta de cada respuesta no está fijada por contrato, así que el lector es tolerante con los nombres
de campo; lo que no reconoce se omite (jamás se inventa un dato).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext
from typing import Any

ALWAYS_SHOWN = ("USD", "USDC", "USDT")        # se listan aunque estén en 0
MAX_TRANSACTIONS = 10
_LIST_KEYS = ("balances", "transactions", "vaults", "contacts", "addresses", "items", "data", "results", "docs", "records",
              "result")


def to_decimal(raw: Any) -> Decimal | None:
    """str/int/Decimal -> Decimal exacto. Un float (si llegara) se toma por su texto, no por su valor binario."""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def amount_str(value: Decimal) -> str:
    """Decimal -> string sin exponente ni ceros de más («12.50» -> «12.5»; «0.00» -> «0»)."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _first(item: dict, names: tuple[str, ...]) -> Any:
    for n in names:
        if n in item and item[n] not in (None, ""):
            return item[n]
    return None


def _records(payload: Any) -> list[dict]:
    """La lista de registros, venga como lista, como {clave: lista} o como mapa moneda -> monto."""
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in _LIST_KEYS:
        inner = payload.get(key)
        if isinstance(inner, list):
            return [x for x in inner if isinstance(x, dict)]
        if isinstance(inner, dict) and key in ("data", "result"):
            return _records(inner)
    return []


def _money_of(raw: Any, names: tuple[str, ...] = ("available", "amount", "value", "balance", "total")) -> tuple[Decimal | None, str | None]:
    """Monto simple o como objeto {amount, currency}; devuelve (monto, moneda si la trae)."""
    if isinstance(raw, dict):
        return to_decimal(_first(raw, names)), _currency(raw)
    return to_decimal(raw), None


def _currency(item: dict) -> str | None:
    cur = _first(item, ("currency", "currencyCode", "currency_code", "asset", "symbol", "code"))
    if isinstance(cur, dict):
        cur = _first(cur, ("code", "symbol", "name"))
    return str(cur).upper() if cur is not None else None


def _rate(item: dict) -> str | None:
    y = item.get("yield")
    raw = _first(y, ("rate",)) if isinstance(y, dict) else _first(item, ("rate", "apy", "apr"))
    if raw is None:
        return None
    text = str(raw).strip()
    return text if text.endswith("%") else (f"{text}%" if to_decimal(text) is not None else None)


def balances(payload: Any) -> list[dict] | None:
    """None si hay datos pero no se reconoció ninguna moneda: mejor error que un falso «saldo 0»."""
    rows: list[tuple[str, Decimal]] = []
    recs = _records(payload)
    if not recs and isinstance(payload, dict):            # mapa {"USD": "12.5", ...}
        inner = payload.get("balances") if isinstance(payload.get("balances"), dict) else payload
        for cur, raw in inner.items():
            amount, _ = _money_of(raw)
            if amount is not None and isinstance(cur, str) and 2 <= len(cur) <= 10:
                rows.append((cur.upper(), amount))
    for item in recs:
        cur = _currency(item)
        raw = _first(item, ("available", "availableBalance", "available_balance", "balance", "amount", "total"))
        amount, inner_cur = _money_of(raw)
        cur = cur or inner_cur
        if cur and amount is not None:
            rows.append((cur, amount))
    if not rows and payload not in (None, [], {}, ""):
        return None
    out: dict[str, Decimal] = {}
    for cur, amount in rows:
        with localcontext() as ctx:               # la suma no redondea a los 28 dígitos por defecto
            ctx.prec = 80
            out[cur] = out[cur] + amount if cur in out else amount
    shown = {c: a for c, a in out.items() if a > 0 or c in ALWAYS_SHOWN}
    for c in ALWAYS_SHOWN:
        shown.setdefault(c, Decimal(0))
    order = lambda c: (0, ALWAYS_SHOWN.index(c)) if c in ALWAYS_SHOWN else (1, c)  # noqa: E731
    return [{"currency": c, "available": amount_str(shown[c])} for c in sorted(shown, key=order)]


def _date(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool):
        secs = float(raw) / 1000 if raw > 10_000_000_000 else float(raw)
        try:
            return datetime.fromtimestamp(secs, UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(raw).strip()
    return text[:40] or None


def _describe(item: dict) -> str | None:
    raw = _first(item, ("description", "concept", "title", "note", "detail", "memo", "label", "counterpartyName"))
    if raw is None:
        cp = _first(item, ("counterparty", "contact", "recipient", "sender", "merchant"))
        raw = _first(cp, ("name", "label", "alias")) if isinstance(cp, dict) else cp
    return " ".join(str(raw).split())[:120] if raw is not None else None


def transactions(payload: Any) -> list[dict]:
    out = []
    for item in _records(payload)[:MAX_TRANSACTIONS]:
        amount, inner_cur = _money_of(_first(item, ("amount", "value", "total", "sourceAmount")))
        kind = _first(item, ("type", "kind", "category", "operationType", "direction"))
        out.append({
            "id": str(_first(item, ("id", "transactionId", "txId", "uuid")) or ""),
            "date": _date(_first(item, ("createdAt", "created_at", "date", "timestamp", "occurredAt", "updatedAt"))),
            "type": str(kind) if kind is not None else None,
            "amount": amount_str(amount) if amount is not None else None,
            "currency": _currency(item) or inner_cur,
            "description": _describe(item),
        })
    return out


def vaults(payload: Any) -> list[dict]:
    out = []
    for item in _records(payload):
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        name = _first(details, ("name", "title", "label", "goal")) or _first(item, ("name", "title", "label"))
        amount, inner_cur = _money_of(_first(item, ("balance", "amount", "available", "total")))
        out.append({
            "name": " ".join(str(name).split())[:80] if name is not None else "Alcancía",
            "balance": amount_str(amount) if amount is not None else None,
            "currency": _currency(item) or inner_cur,
            "rate": _rate(item),
        })
    return out


# ---------------------------------------------------------------------------------------------------- lectura ampliada
# Detalle de alcancía, contactos, direcciones de depósito y un movimiento. Misma regla: tolerante con los nombres de campo,
# nunca inventa un dato, y los montos salen como string decimal.
MAX_CONTACTS = 30
MAX_VAULT_DETAILS = 10
_ID_KEYS = ("id", "transactionId", "txId", "uuid", "contactId", "vaultId")
_ADDRESS_KEYS = ("address", "value", "accountNumber", "account", "cbu", "cvu", "iban", "alias", "phone", "phoneNumber",
                 "username", "tag")
_DEST_LABELS = {"bank_account": "Cuenta bancaria", "phone": "Celular", "belo_tag": "Usuario de belo"}
_STATUS_LABELS = {"success": "Completado", "pending": "En proceso", "failed": "No se completó"}
_STATUS_MAP = {"success": "success", "succeeded": "success", "completed": "success", "complete": "success",
               "settled": "success", "done": "success", "confirmed": "success",
               "failed": "failed", "rejected": "failed", "cancelled": "failed", "canceled": "failed", "expired": "failed",
               "pending": "pending", "processing": "pending", "in_progress": "pending", "awaiting_confirmation": "pending"}


def _unwrap(payload: Any, keys: tuple[str, ...]) -> Any:
    """`{"vault": {...}}` o `{"data": {...}}` -> el objeto de adentro; cualquier otra forma queda como llegó."""
    if isinstance(payload, dict):
        for key in keys:
            if isinstance(payload.get(key), dict):
                return payload[key]
    return payload


def _ident(item: dict) -> str | None:
    raw = _first(item, _ID_KEYS)
    return str(raw)[:120] if raw is not None else None


def _name_of(item: dict, default: str) -> str:
    details = item.get("details") if isinstance(item.get("details"), dict) else {}
    raw = (_first(details, ("name", "title", "label", "goal"))
           or _first(item, ("name", "displayName", "fullName", "title", "label", "nickname")))
    return " ".join(str(raw).split())[:80] if raw is not None else default


def mask_value(value: str) -> str:
    """Solo las últimas 4 posiciones: lo que se muestra de una cuenta antes de elegirla."""
    value = value.strip()
    return "*" * len(value) if len(value) <= 4 else "*" * min(len(value) - 4, 8) + value[-4:]


def vault_ids(payload: Any) -> list[str | None]:
    """Id de cada alcancía de `belo_list_vaults`, en el mismo orden que `vaults()` (None si una no trae id)."""
    return [_ident(item) for item in _records(payload)]


def _earned(raw: Any, key: str) -> str | None:
    if not isinstance(raw, dict):
        return None
    value = to_decimal(raw.get(key))
    return amount_str(value) if value is not None else None


def vault_detail(payload: Any) -> dict | None:
    """Una alcancía con lo ganado (`earned`: hoy, mes y total). None si la forma no se reconoce."""
    item = _unwrap(payload, ("vault", "data", "result"))
    if not isinstance(item, dict) or not item:
        return None
    amount, inner_cur = _money_of(_first(item, ("balance", "amount", "available", "total")))
    earned = item.get("earned") if isinstance(item.get("earned"), dict) else None
    if earned is None and amount is None:
        return None
    return {"name": _name_of(item, "Alcancía"), "currency": _currency(item) or inner_cur,
            "balance": amount_str(amount) if amount is not None else None, "rate": _rate(item),
            "earned": None if earned is None else {k: _earned(earned, k) for k in ("today", "month", "total")}}


def destination_kind(address_type: Any) -> str:
    """Tipo de cuenta de belo -> tipo de destino de Elo. Lo que no se reconoce es cuenta bancaria; la persona lo corrige."""
    word = re.sub(r"[^A-Z]", "", str(address_type or "").upper())
    if any(w in word for w in ("PHONE", "MOBILE", "CELL")):
        return "phone"
    if "BELO" in word or word in ("USERNAME", "TAG", "HANDLE"):
        return "belo_tag"
    return "bank_account"


def _accounts(item: dict, *, full: bool) -> list[dict]:
    raw = _first(item, ("addresses", "accounts"))
    out = []
    for a in (raw if isinstance(raw, list) else []):
        if not isinstance(a, dict):
            continue
        value = _first(a, _ADDRESS_KEYS)
        kind = destination_kind(_first(a, ("addressType", "type", "kind")))
        text = str(value).strip() if value is not None and not isinstance(value, (dict, list)) else None
        if not text and full:
            continue                                    # sin dato de cuenta no hay nada que rellenar
        row = {"kind": kind, "type_label": _DEST_LABELS[kind], "masked": mask_value(text) if text else None}
        if full and text:
            row["address"] = text[:200]
        out.append(row)
    return out[:10]


def contacts(payload: Any) -> list[dict]:
    """Libreta de contactos para elegir: nombre y tipo de cuenta enmascarado, nunca el número completo."""
    out = []
    for item in _records(payload)[:MAX_CONTACTS]:
        ident = _ident(item)
        if ident:
            out.append({"id": ident, "name": _name_of(item, "Contacto"), "accounts": _accounts(item, full=False)})
    return out


def contact(payload: Any) -> dict | None:
    """Un contacto con sus cuentas completas (solo para rellenar el formulario de la persona nueva)."""
    item = _unwrap(payload, ("contact", "data", "result"))
    if not isinstance(item, dict):
        return None
    ident = _ident(item)
    if not ident:
        return None
    return {"id": ident, "name": _name_of(item, "Contacto"), "accounts": _accounts(item, full=True)}


_BELOTAG_RE = re.compile(r"^@?[\w.\-]{1,60}$")


def own_belotag(payload: Any) -> str | None:
    """El belotag de la propia cuenta, de la libreta: el contacto `tier: self` con una dirección de tipo BELOTAG. None si
    la forma no lo trae o no es un belotag razonable (la pantalla entonces no muestra nada)."""
    for item in _records(payload):
        if str(item.get("tier") or "").strip().lower() != "self":
            continue
        raw = _first(item, ("addresses", "accounts"))
        for a in (raw if isinstance(raw, list) else []):
            if not isinstance(a, dict) or re.sub(r"[^A-Z]", "", str(_first(a, ("addressType", "type", "kind")) or "").upper()) != "BELOTAG":
                continue
            value = _first(a, _ADDRESS_KEYS)
            text = str(value).strip() if isinstance(value, (str, int)) else ""
            if _BELOTAG_RE.match(text):
                return text
    return None


def deposit_addresses(payload: Any, default_currency: str | None = None) -> list[dict]:
    """Direcciones para recibir: una por moneda y red. Acepta una lista plana o una moneda con sus redes dentro."""
    out: list[dict] = []
    items = _records(payload) or ([payload] if isinstance(payload, dict) else [])
    for item in items:
        nested = item.get("networks") if isinstance(item.get("networks"), list) else None
        currency = _currency(item) or default_currency
        for row in ([x for x in nested if isinstance(x, dict)] if nested else [item]):
            address = _first(row, ("address", "depositAddress", "value"))
            network = _first(row, ("network", "networkName", "chain", "blockchain"))
            cur = _currency(row) or currency
            if address is None or network is None or cur is None:
                continue
            memo = _first(row, ("memo", "tag", "destinationTag"))
            out.append({"currency": cur, "network": " ".join(str(network).split())[:40],
                        "address": str(address).strip()[:200], "memo": str(memo)[:60] if memo is not None else None})
    return out


def transaction_detail(payload: Any) -> dict | None:
    """Un movimiento con su estado actual: `pending`, `success`, `failed` o `unknown`."""
    item = _unwrap(payload, ("transaction", "data", "result"))
    if not isinstance(item, dict) or not item:
        return None
    amount, inner_cur = _money_of(_first(item, ("amount", "value", "total", "sourceAmount")))
    kind = _first(item, ("type", "kind", "category", "operationType"))
    raw_status = _first(item, _STATUS_KEYS)
    state = _STATUS_MAP.get(_type_name(raw_status), "unknown") if raw_status is not None else "unknown"
    return {"id": _ident(item), "date": _date(_first(item, _DATE_KEYS)), "type": str(kind)[:40] if kind is not None else None,
            "amount": amount_str(amount) if amount is not None else None, "currency": _currency(item) or inner_cur,
            "description": _describe(item), "counterparty": _counterparty(item),
            "status": state, "status_label": _STATUS_LABELS.get(state, "Estado sin confirmar")}


# ---------------------------------------------------------------------------------------------------- movimientos reales
# Lectura de la actividad de la cuenta para el reparto (cobros) y los gastos. A diferencia de `transactions()` (que solo
# muestra), aquí cada movimiento se CLASIFICA y los de un tipo que no conocemos se ignoran (nunca se adivinan): el
# llamador recibe sus nombres para registrarlos en el log, sin ningún otro dato del movimiento.
DOLLAR_CURRENCIES = ("USD", "USDT", "USDC")            # dólares digitales: se cuentan 1 a 1 como USD
TRACKED_CURRENCIES = ("USD", "ARS", "PEN")             # lo que el registro sabe guardar y convertir
_IN_TYPES = frozenset({"deposit", "deposits", "cash_in", "top_up", "topup", "incoming_transfer", "transfer_in",
                       "transfer_received", "received_transfer", "incoming", "income", "receive", "received"})
_OUT_TYPES = frozenset({"payment", "payments", "purchase", "purchases", "card_purchase", "card_payment",
                        "bill_payment", "expense"})
_AMBIGUOUS_TYPES = frozenset({"transfer", "transfers"})        # el sentido sale de otro campo
_IN_WORDS = frozenset({"in", "incoming", "inbound", "credit", "received", "deposit"})
_OUT_WORDS = frozenset({"out", "outgoing", "outbound", "debit", "sent", "withdrawal"})
_DONE_STATUS = frozenset({"success", "succeeded", "completed", "complete", "confirmed", "settled", "done", "paid"})
_TYPE_KEYS = ("type", "kind", "operationType", "operation_type", "category")
_DIRECTION_KEYS = ("direction", "flow", "side")
_STATUS_KEYS = ("status", "state")
_DATE_KEYS = ("createdAt", "created_at", "date", "timestamp", "occurredAt", "occurred_at", "updatedAt")
MAX_TYPE_NAME = 40


@dataclass(frozen=True)
class RealMovement:
    id: str
    occurred_at: datetime
    direction: str                  # "in" | "out"
    kind: str                       # tipo normalizado: deposit, transfer_in, payment...
    amount_minor: int               # centavos de `currency`
    currency: str                   # USD (incluye USDT/USDC), ARS o PEN
    counterparty: str | None
    description: str | None
    raw_currency: str               # la moneda tal cual llegó (para el log y el registro crudo)


@dataclass
class MovementBatch:
    movements: list[RealMovement] = field(default_factory=list)
    unknown_types: set[str] = field(default_factory=set)
    ignored_currencies: set[str] = field(default_factory=set)
    seen_ids: set[str] = field(default_factory=set)       # todos los ids de la página (paginar sin repetir)


def _type_name(raw: Any) -> str:
    """Nombre de tipo normalizado (minúsculas, `_`), acotado: es lo único del movimiento que va al log."""
    text = re.sub(r"[\s\-./]+", "_", str(raw).strip().lower())
    return "".join(ch for ch in text if ch.isalnum() or ch == "_")[:MAX_TYPE_NAME]


def _moment(raw: Any) -> datetime | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, Decimal, float)):
        secs = float(raw) / 1000 if raw > 10_000_000_000 else float(raw)
        try:
            return datetime.fromtimestamp(secs, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _counterparty(item: dict) -> str | None:
    cp = _first(item, ("counterpartyName", "counterparty", "merchant", "contact", "recipient", "sender"))
    if isinstance(cp, dict):
        cp = _first(cp, ("name", "label", "alias"))
    return " ".join(str(cp).split())[:80] if cp is not None else None


def _direction(kind: str, item: dict) -> str | None:
    if kind in _IN_TYPES:
        return "in"
    if kind in _OUT_TYPES:
        return "out"
    if kind in _AMBIGUOUS_TYPES:
        word = _first(item, _DIRECTION_KEYS)
        word = _type_name(word) if word is not None else ""
        return "in" if word in _IN_WORDS else "out" if word in _OUT_WORDS else None
    return None


def _cents(amount: Decimal) -> int:
    return int((abs(amount) * 100).to_integral_value(rounding=ROUND_DOWN))


def movements(payload: Any) -> MovementBatch:
    """Movimientos de una página de `belo_list_transactions`, listos para el registro.

    Entran: depósitos y transferencias recibidas («in»), y pagos y compras («out»), terminados con éxito (sin estado, o
    uno final). Quedan fuera sin ruido: lo pendiente o fallido (entra cuando se confirme), las transferencias enviadas y
    las monedas que el registro no maneja. Un TIPO desconocido se ignora y su nombre queda en `unknown_types`."""
    batch = MovementBatch()
    for item in _records(payload):
        ident = _first(item, ("id", "transactionId", "txId", "uuid"))
        if ident is None:
            continue
        ident = str(ident)[:120]
        batch.seen_ids.add(ident)
        status = _first(item, _STATUS_KEYS)
        if status is not None and _type_name(status) not in _DONE_STATUS:
            continue
        raw_kind = _first(item, _TYPE_KEYS)
        kind = _type_name(raw_kind) if raw_kind is not None else ""
        direction = _direction(kind, item)
        if direction is None:
            batch.unknown_types.add(kind or "sin_tipo")
            continue
        if kind in _AMBIGUOUS_TYPES and direction == "out":
            continue                                    # transferencia enviada: no es un gasto ni un cobro
        amount, inner_cur = _money_of(_first(item, ("amount", "value", "total", "sourceAmount")))
        raw_currency = _currency(item) or inner_cur
        when = _moment(_first(item, _DATE_KEYS))
        if amount is None or raw_currency is None or when is None:
            continue
        currency = "USD" if raw_currency in DOLLAR_CURRENCIES else raw_currency
        if currency not in TRACKED_CURRENCIES:
            batch.ignored_currencies.add(raw_currency[:10])
            continue
        minor = _cents(amount)
        if minor <= 0:
            continue
        batch.movements.append(RealMovement(
            id=ident, occurred_at=when, direction=direction, kind="transfer_in" if kind in _AMBIGUOUS_TYPES else kind,
            amount_minor=minor, currency=currency, counterparty=_counterparty(item), description=_describe(item),
            raw_currency=raw_currency))
    return batch
