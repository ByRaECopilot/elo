"""Normaliza lo que devuelve el MCP de belo (solo lectura) a la forma que consume el panel.

Los montos llegan como strings decimales y NUNCA pasan por float: se validan con `Decimal` y salen como string.
La forma exacta de cada respuesta no está fijada por contrato, así que el lector es tolerante con los nombres
de campo; lo que no reconoce se omite (jamás se inventa un dato).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

ALWAYS_SHOWN = ("USD", "USDC", "USDT")        # se listan aunque estén en 0
MAX_TRANSACTIONS = 10
_LIST_KEYS = ("balances", "transactions", "vaults", "items", "data", "results", "docs", "records", "result")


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
