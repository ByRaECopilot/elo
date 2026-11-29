"""Transferencias belo→belo por MCP: cotizar, confirmar y leer el estado. Parte del firmante: es la única vía por la que
Elo pide a belo que mueva dinero entre cuentas de belo.

Qué hace cumplir este módulo (todo fail-closed, en código):
- Solo tres herramientas, por nombre exacto y con el hash del `inputSchema` que se descubrió con el dueño
  (`docs/belo-mcp-tools.json`). `tools/list` debe devolver ese mismo esquema antes de cada llamada: si cambió,
  `TRANSFER_SCHEMA_DRIFT` y no se llama.
- Solo rieles belo→belo (`BELOTAG`, `EMAIL`, `USER`) y solo USDT. Nada on-chain, ni CVU/CBU, ni Pix, ni swap.
- Los argumentos se arman aquí, con exactamente las claves del esquema. Nunca se manda `waitForApproval`.
- `confirm` NUNCA se reintenta: una llamada, sin bucle ni renovación del token. Lo que falla antes de enviarla es
  `WriteNotSent`; lo que falla después es ambiguo y sube como excepción cruda (el servicio lo registra como `unknown`).
- belo no ejecuta al confirmar: le pide al titular que apruebe en su app. `confirm` devuelve `awaiting_approval` (cuenta
  propia) o un enlace de belo para revisar; el resultado final se lee con `get_transaction`.
- Las respuestas se decodifican con tope de tamaño y profundidad; un estado que no se reconoce es `unknown`.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from .mcp_adapter import RawToolResult, SessionFactory, _payload
from .port import WriteNotSent
from .safejson import Unparseable
from .tools import schema_sha256

log = logging.getLogger("apoyo.belo_write")

# Nombre y hash del `inputSchema` de cada herramienta, tal como belo las publicó al descubrirlas con el dueño.
TRANSFER_TOOLS: dict[str, tuple[str, str]] = {
    "preview": ("belo_preview_transfer", "4566647f01c81b97f8310fc2557d534cda6c7ea1d7bd64f91da2b0b927344485"),
    "confirm": ("belo_confirm_transfer", "d4769a1b3f2d7aa3de4f2873b64c0ef29ca96acf86dcce7ab9e693116127c6cd"),
    "status": ("belo_get_transaction", "4c99d814c6a8f5e1303fe4173c4318c051a77247181e860ff84e9e6738585145"),
    "preview_swap": ("belo_preview_swap", "bd02f36689e5a802a369d28544a8a03ee5bd5f61f9d4ce9a3c9a630138186134"),
    "confirm_swap": ("belo_confirm_swap", "fbeb22f9ee092e57ca52426fa742eaed91f0a87deacfb20be668fae6e56ad207"),
}
# Cambio de moneda: UN solo par, USDT/PERt (soles), en las dos direcciones. `type` es relativo a la base (USDT):
# SELL con el monto en USDT (USDT → soles) o BUY con el monto en PERt (soles → USDT). Nada más.
SWAP_PAIR = "USDT/PERt"
SWAP_SIDES = frozenset({("SELL", "USDT"), ("BUY", "PERt")})
SWAP_PRICE_TOLERANCE = Decimal("0.005")       # el `price` debe ser coherente (0,5 %) con los dos montos de las patas
ALLOWED_ADDRESS_TYPES = frozenset({"BELOTAG", "EMAIL", "USER"})
SENDING_CURRENCY = "USDT"
TX_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")
OPEN_TIMEOUT_S = 6.0           # abrir + `tools/list`; junto con CALL_TIMEOUT_S queda bajo el tope del ejecutor (15 s)
CALL_TIMEOUT_S = 7.0
_URL_KEYS = ("url", "link", "approvalUrl", "approval_url", "reviewUrl", "review_url", "confirmUrl", "confirm_url")
_SCALAR_LIMIT = 80

ConfirmState = Literal["awaiting_approval", "link", "pending", "success", "failed", "unknown"]
TxStatus = Literal["awaiting_approval", "pending", "success", "failed", "unknown"]
ApprovalStatus = Literal["awaiting", "approved", "rejected", "expired"]


class TransferUnavailable(Exception):
    """La cotización no se pudo obtener o no sirve. No movió nada: `code` es un texto fijo y seguro."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TransferQuote:
    transaction_id: str
    amount: Decimal
    fee: Decimal
    exchange_rate: str | None
    expires_at: datetime
    debits: tuple[dict[str, str], ...]        # lo que paga cada saldo, solo escalares recortados


@dataclass(frozen=True)
class ConfirmAck:
    state: ConfirmState
    approval_expires_at: datetime | None
    review_url: str | None
    code: str | None


@dataclass(frozen=True)
class TransactionState:
    status: TxStatus
    approval: ApprovalStatus | None
    code: str | None
    amount: Decimal | None


@dataclass(frozen=True)
class SwapQuote:
    """Cotización de un cambio USDT↔PERt. `price` son PERt por USDT; `usdt` y `pen` son los montos de las dos patas."""

    transaction_id: str
    price: Decimal
    usdt: Decimal
    pen: Decimal
    expires_at: datetime


class TransferPort(Protocol):
    """Cada llamada dice en nombre de QUÉ espacio se hace: el cliente usa el token de escritura de ese espacio y de ningún otro."""

    async def preview(self, *, space_id: str, address: str, address_type: str, amount: Decimal) -> TransferQuote: ...
    async def confirm(self, *, space_id: str, transaction_id: str) -> ConfirmAck: ...
    async def preview_swap(self, *, space_id: str, side: str, quote_currency: str, amount: Decimal) -> SwapQuote: ...
    async def confirm_swap(self, *, space_id: str, transaction_id: str) -> ConfirmAck: ...
    async def get_transaction(self, *, space_id: str, transaction_id: str) -> TransactionState: ...


# ------------------------------------------------------------------------------------------------ adaptador
class McpTransferClient:
    def __init__(self, token: Callable[[str], Awaitable[str]], factory: SessionFactory,
                 clock: Callable[[], datetime] | None = None) -> None:
        """`token(space_id)`: el token de escritura de ESE espacio (falla si no tiene uno vigente)."""
        self._token, self._factory = token, factory
        self._clock = clock or (lambda: datetime.now(UTC))

    async def _call(self, space_id: str, role: str, args: dict[str, str], parse: Callable[[RawToolResult], Any]) -> Any:
        name, expected = TRANSFER_TOOLS[role]
        try:
            if not isinstance(space_id, str) or not space_id:
                raise LookupError("sin espacio")
            token = await self._token(space_id)
        except Exception:  # noqa: BLE001 — vínculo ausente, vencido o ilegible: no hay llamada
            raise WriteNotSent("TRANSFER_LINK_MISSING") from None
        stack = AsyncExitStack()
        try:
            try:
                async with asyncio.timeout(OPEN_TIMEOUT_S):
                    session = await stack.enter_async_context(self._factory(token))
                    tools = await session.list_tools()
            except Exception:  # noqa: BLE001 — antes de enviar la llamada: se sabe que no salió nada
                raise WriteNotSent("TRANSFER_CONNECT_FAILED") from None
            descriptor = next((t for t in tools if t.name == name), None)
            if descriptor is None:
                raise WriteNotSent("TRANSFER_TOOL_NOT_OFFERED")
            if schema_sha256(descriptor.input_schema) != expected:
                raise WriteNotSent("TRANSFER_SCHEMA_DRIFT")
            schema = descriptor.input_schema if isinstance(descriptor.input_schema, dict) else {}
            props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
            required = schema.get("required") if isinstance(schema.get("required"), list) else []
            if not set(args) <= set(props) or not set(required) <= set(args):
                raise WriteNotSent("TRANSFER_ARGS_NOT_ALLOWED")
            async with asyncio.timeout(CALL_TIMEOUT_S):       # desde aquí, cualquier fallo es ambiguo
                raw = await session.call_tool(name, args)
            return parse(raw)                                   # la respuesta se interpreta antes de cerrar la sesión
        finally:
            try:
                await stack.aclose()
            except BaseException as exc:  # noqa: BLE001 — cerrar no puede borrar un resultado ya obtenido
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                log.debug("belo_transfer_close_failed %s", type(exc).__name__)

    # ------------------------------------------------------------------------------------ operaciones del puerto
    async def preview(self, *, space_id: str, address: str, address_type: str, amount: Decimal) -> TransferQuote:
        if address_type not in ALLOWED_ADDRESS_TYPES:
            raise WriteNotSent("TRANSFER_RAIL_NOT_ALLOWED")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise WriteNotSent("TRANSFER_AMOUNT_INVALID")
        if not isinstance(address, str) or not address.strip() or len(address) > 120:
            raise WriteNotSent("TRANSFER_ADDRESS_INVALID")
        args = {"address": address.strip(), "addressType": address_type, "currency": SENDING_CURRENCY,
                "quoteAmount": format(amount.quantize(Decimal("0.01"), rounding=ROUND_DOWN), "f")}
        return await self._call(space_id, "preview", args, self._parse_quote)

    async def confirm(self, *, space_id: str, transaction_id: str) -> ConfirmAck:
        if not TX_ID_RE.match(transaction_id or ""):
            raise WriteNotSent("TRANSFER_TX_INVALID")
        return await self._call(space_id, "confirm", {"transactionId": transaction_id}, self._parse_confirm)

    async def get_transaction(self, *, space_id: str, transaction_id: str) -> TransactionState:
        if not TX_ID_RE.match(transaction_id or ""):
            raise WriteNotSent("TRANSFER_TX_INVALID")
        return await self._call(space_id, "status", {"transactionId": transaction_id}, self._parse_status)

    async def preview_swap(self, *, space_id: str, side: str, quote_currency: str, amount: Decimal) -> SwapQuote:
        if (side, quote_currency) not in SWAP_SIDES:
            raise WriteNotSent("SWAP_PAIR_NOT_ALLOWED")
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise WriteNotSent("SWAP_AMOUNT_INVALID")
        args = {"pairCode": SWAP_PAIR, "type": side, "quoteCurrency": quote_currency,
                "quoteAmount": format(amount.quantize(Decimal("0.01"), rounding=ROUND_DOWN), "f")}
        gives = "USDT" if side == "SELL" else "PERT"            # la pata que se ENTREGA según lo pedido
        return await self._call(space_id, "preview_swap", args, lambda raw: self._parse_swap_quote(raw, gives))

    async def confirm_swap(self, *, space_id: str, transaction_id: str) -> ConfirmAck:
        if not TX_ID_RE.match(transaction_id or ""):
            raise WriteNotSent("TRANSFER_TX_INVALID")
        return await self._call(space_id, "confirm_swap", {"transactionId": transaction_id}, self._parse_confirm)

    # ------------------------------------------------------------------------------------ interpretación
    def _parse_quote(self, raw: RawToolResult) -> TransferQuote:
        """Cualquier forma inesperada es `TransferUnavailable`: una cotización a medias no se usa. Aún no se movió nada."""
        try:
            payload = _payload(raw)
        except Unparseable:
            raise TransferUnavailable("QUOTE_UNPARSEABLE") from None
        if raw.is_error or not isinstance(payload, dict):
            raise TransferUnavailable(_error_code(payload) or "QUOTE_REJECTED")
        tx_id = payload.get("id")
        amount, fee = _decimal(payload.get("amount")), _decimal(payload.get("fee"))
        expires = _instant(payload.get("expiresAt"))
        if not isinstance(tx_id, str) or not TX_ID_RE.match(tx_id) or amount is None or fee is None or expires is None:
            raise TransferUnavailable("QUOTE_UNEXPECTED_SHAPE")
        rate = payload.get("exchangeRate")
        debits = payload.get("debits")
        shown: list[dict[str, str]] = []
        for item in debits if isinstance(debits, list) else []:
            if isinstance(item, dict):
                shown.append({str(k)[:40]: _scalar_text(v) for k, v in item.items() if _scalar_text(v)})
        return TransferQuote(tx_id, amount, fee, _scalar_text(rate) or None, expires, tuple(shown[:6]))

    def _parse_swap_quote(self, raw: RawToolResult, gives: str) -> SwapQuote:
        """Cualquier forma inesperada es `TransferUnavailable`: una cotización a medias no se usa. Aún no se movió nada.
        `gives`: la pata que la orden entrega (`USDT` o `PERT`). Si la respuesta les pone rol a las patas (`from`/`to`,
        `debit`/`credit`, `side`) y el rol contradice la dirección pedida, la cotización no sirve."""
        try:
            payload = _payload(raw)
        except Unparseable:
            raise TransferUnavailable("QUOTE_UNPARSEABLE") from None
        if raw.is_error or not isinstance(payload, dict):
            raise TransferUnavailable(_error_code(payload) or "QUOTE_REJECTED")
        tx_id, price, expires = payload.get("id"), _decimal(payload.get("price")), _instant(payload.get("expiresAt"))
        with_roles = _swap_legs_roles(payload)
        if (not isinstance(tx_id, str) or not TX_ID_RE.match(tx_id) or price is None or price <= 0 or expires is None
                or with_roles is None):
            raise TransferUnavailable("QUOTE_UNEXPECTED_SHAPE")
        for name, (_, role) in with_roles.items():
            if role is not None and role != ("out" if name == gives else "in"):
                raise TransferUnavailable("QUOTE_UNEXPECTED_SHAPE")
        usdt, pen = with_roles["USDT"][0], with_roles["PERT"][0]
        rate = pen / usdt
        # el precio debe ser el de las dos patas (en PERt por USDT o su inverso): una cotización que no cuadra no se usa
        if abs(price - rate) > rate * SWAP_PRICE_TOLERANCE and abs(price - 1 / rate) > (1 / rate) * SWAP_PRICE_TOLERANCE:
            raise TransferUnavailable("QUOTE_PRICE_INCOHERENT")
        return SwapQuote(tx_id, rate, usdt, pen, expires)

    def _parse_confirm(self, raw: RawToolResult) -> ConfirmAck:
        try:
            payload = _payload(raw)
        except Unparseable:
            return ConfirmAck("unknown", None, None, "UNPARSEABLE")
        if not isinstance(payload, dict):
            return ConfirmAck("unknown", None, None, "UNPARSEABLE")
        code = _error_code(payload)
        if raw.is_error:
            return ConfirmAck("unknown", None, None, code or "TOOL_ERROR")      # un error no prueba que no haya salido
        status = payload.get("status")
        url = _review_url(payload)
        approval_expires = _instant(payload.get("approvalExpiresAt"))
        if status == "awaiting_approval":
            return ConfirmAck("awaiting_approval", approval_expires, url, None)
        if status in ("pending", "success", "failed"):
            return ConfirmAck(status, approval_expires, url, code if status == "failed" else None)
        if url is not None and status is None:
            return ConfirmAck("link", approval_expires, url, None)
        return ConfirmAck("unknown", approval_expires, url, "UNRECOGNIZED_STATUS")

    def _parse_status(self, raw: RawToolResult) -> TransactionState:
        try:
            payload = _payload(raw)
        except Unparseable:
            return TransactionState("unknown", None, "UNPARSEABLE", None)
        if not isinstance(payload, dict):
            return TransactionState("unknown", None, "UNPARSEABLE", None)
        code = _error_code(payload)
        if raw.is_error:
            return TransactionState("unknown", None, code or "TOOL_ERROR", None)
        status = payload.get("status")
        approval = payload.get("approval")
        approval_status = approval.get("status") if isinstance(approval, dict) else None
        if approval_status not in ("awaiting", "approved", "rejected", "expired"):
            approval_status = None
        if status not in ("awaiting_approval", "pending", "success", "failed"):
            return TransactionState("unknown", approval_status, "UNRECOGNIZED_STATUS", None)
        return TransactionState(status, approval_status, code if status == "failed" else None,
                                _decimal(payload.get("amount")))


# ------------------------------------------------------------------------------------------------ utilidades
_CURRENCY_KEYS = ("currency", "asset", "symbol", "code")
_AMOUNT_KEYS = ("amount", "value")
_LEG_ALIASES = {"USDT": "USDT", "PERT": "PERT", "PEN": "PERT"}


_OUT_WORDS = frozenset({"from", "give", "debit", "pay", "sell", "source", "out", "send", "sent"})
_IN_WORDS = frozenset({"to", "get", "credit", "receive", "buy", "destination", "in", "received", "target"})


def _role(word: Any) -> str | None:
    """`out` (lo que se entrega) o `in` (lo que se recibe) según cómo la respuesta llame a la pata; None si no dice."""
    low = word.strip().lower() if isinstance(word, str) else ""
    return "out" if low in _OUT_WORDS else "in" if low in _IN_WORDS else None


def _swap_legs_roles(payload: Any) -> dict[str, tuple[Decimal, str | None]] | None:
    """Las dos patas de un cambio: `{USDT: (monto, rol), PERT: (monto, rol)}`, o None si la respuesta no las muestra EXACTAMENTE
    una vez cada una. Una pata es un objeto con moneda y monto (`from`/`to`, una lista `legs`, etc.) o un par plano
    `<prefijo>Currency` + `<prefijo>Amount`. El rol sale del nombre con que la respuesta llama a la pata (`from`/`to`,
    `debit`/`credit`…) o de su campo `side`/`role`/`direction`; sin nombre, es None. Lo que se llama `fee`/`commission` no es una
    pata. Todo lo raro es None."""
    found: list[tuple[str, Decimal, str | None]] = []

    def leg(currency: Any, amount: Any, role: str | None) -> None:
        if isinstance(currency, str):
            dec = _decimal(amount)
            if dec is not None:
                found.append((currency.strip().upper(), dec, role))

    def walk(node: Any, depth: int, role: str | None) -> None:
        if depth > 4:
            return
        if isinstance(node, dict):
            cur = next((node[k] for k in _CURRENCY_KEYS if isinstance(node.get(k), str)), None)
            amt = next((node[k] for k in _AMOUNT_KEYS if k in node and not isinstance(node[k], (dict, list))), None)
            if cur is not None and amt is not None:
                own = next((_role(node[k]) for k in ("side", "role", "direction") if _role(node.get(k))), None)
                leg(cur, amt, own or role)
                return
            for key, value in node.items():
                low = str(key).lower()
                if "fee" in low or "commission" in low:
                    continue
                if low.endswith("currency") and low != "currency":
                    prefix = str(key)[: -len("currency")]
                    other = next((node[k] for k in (prefix + "Amount", prefix + "amount") if k in node), None)
                    if other is not None:
                        leg(value, other, _role(prefix) or role)
                        continue
                if isinstance(value, (dict, list)):
                    walk(value, depth + 1, _role(key) or role)
        elif isinstance(node, list):
            for item in node[:8]:
                walk(item, depth + 1, role)

    walk(payload, 0, None)
    names = [_LEG_ALIASES.get(c) for c, _, _ in found]
    if len(found) != 2 or None in names or set(names) != {"USDT", "PERT"}:
        return None
    out = {name: (amount, role) for name, (_, amount, role) in zip(names, found, strict=True)}
    return out if all(v[0] > 0 for v in out.values()) else None


def _swap_legs(payload: Any) -> dict[str, Decimal] | None:
    """Solo los montos de las dos patas (ver `_swap_legs_roles`)."""
    legs = _swap_legs_roles(payload)
    return None if legs is None else {name: amount for name, (amount, _) in legs.items()}


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return dec if dec.is_finite() else None


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else None


def _scalar_text(value: Any) -> str:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)[:_SCALAR_LIMIT]


def _error_code(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("error_code", "errorCode", "code", "error"):
        v = payload.get(key)
        if isinstance(v, str) and 0 < len(v) <= 80 and re.fullmatch(r"[A-Za-z0-9_.:-]+", v):
            return v
        if isinstance(v, dict) and isinstance(v.get("code"), str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", v["code"]):
            return v["code"]
    return None


_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_FORBIDDEN_URL_CHARS = frozenset({chr(92), "%", ";"})      # contrabarra, porcentaje y punto y coma


def _is_belo_url(value: Any) -> bool:
    """https hacia belo.app o un subdominio suyo y nada más. Se valida el texto ANTES de interpretarlo, porque los
    analizadores de URL no coinciden entre sí (contrabarra, `%`, `;`, tabuladores): sin userinfo ni puerto (el `netloc` es exactamente el
    host), sin caracteres de control, espacios ni no-ASCII, y con cada etiqueta del host válida."""
    if not isinstance(value, str) or not 0 < len(value) <= 500:
        return False
    if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F or ch in _FORBIDDEN_URL_CHARS for ch in value):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.netloc != host or parsed.username or parsed.password or parsed.port:
        return False
    if len(host) > 253 or not (host == "belo.app" or host.endswith(".belo.app")):
        return False
    return all(_LABEL.match(label) for label in host.split("."))


def _review_url(payload: dict) -> str | None:
    """El enlace de belo para revisar y confirmar: solo las claves documentadas y solo si pasa `_is_belo_url`. No se recorre
    el resto de la respuesta: nunca se le muestra a nadie un enlace de otro dominio."""
    for key in _URL_KEYS:
        if _is_belo_url(payload.get(key)):
            return payload[key]
    approval = payload.get("approval")
    if isinstance(approval, dict):
        for key in _URL_KEYS:
            if _is_belo_url(approval.get(key)):
                return approval[key]
    return None
