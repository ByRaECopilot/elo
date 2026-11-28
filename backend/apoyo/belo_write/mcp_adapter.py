"""Adaptador MCP del escritor. Reglas que este módulo hace cumplir, todas fail-closed:

- Solo se llaman herramientas de la lista blanca (nombre EXACTO) y con argumentos de forma exacta, armados aquí.
- Antes de llamar, `tools/list` debe devolver para esa herramienta el mismo `inputSchema` (hash fijado): si cambió,
  `WRITE_SCHEMA_DRIFT` y no se llama.
- Una escritura NUNCA se reintenta. No hay renovación de token ni bucle de reintento en ningún camino de este archivo.
- Lo que falla antes de enviar la llamada es `WriteNotSent`; lo que falla después es ambiguo y sube como excepción cruda
  (el servicio lo registra como `unknown`).
- La respuesta se decodifica con tope de tamaño y profundidad y se traduce con un mapeo CERRADO de estados: lo que no
  se reconoce es `unknown`, jamás `success` ni `failed`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Protocol

from .port import InitiateResult, StatusResult, VaultInfo, WriteNotSent
from .safejson import Unparseable, decode_limited, structure_depth_ok
from .tools import ResponseMap, ToolSpec, WriteToolsConfig, schema_sha256

log = logging.getLogger("apoyo.belo_write")

MCP_URL = "https://b2b.belo.app/mcp"
OPEN_TIMEOUT_S = 20.0
CALL_TIMEOUT_S = 25.0
_ERROR_FIELDS = ("error_code", "errorCode", "code", "error")
_SAFE_KEYS = ("error", "error_code", "errorCode", "code", "message", "expiresAt", "expires_at")


@dataclass(frozen=True)
class ToolDescriptor:
    name: str
    input_schema: Any


@dataclass(frozen=True)
class RawToolResult:
    is_error: bool
    text: str | None
    structured: Any = None


class McpSession(Protocol):
    async def list_tools(self) -> list[ToolDescriptor]: ...
    async def call_tool(self, name: str, arguments: dict) -> RawToolResult: ...


SessionFactory = Callable[[str], AbstractAsyncContextManager[McpSession]]


# ------------------------------------------------------------------------------------------------ transporte real
class _SdkSession:
    def __init__(self, session: Any) -> None:
        self._s = session

    async def list_tools(self) -> list[ToolDescriptor]:
        res = await self._s.list_tools()
        out = []
        for t in getattr(res, "tools", None) or []:
            schema = getattr(t, "input_schema", None)
            if schema is None:
                schema = getattr(t, "inputSchema", None)
            out.append(ToolDescriptor(str(t.name), schema))
        return out

    async def call_tool(self, name: str, arguments: dict) -> RawToolResult:
        res = await self._s.call_tool(name, arguments)
        text = next((b.text for b in (getattr(res, "content", None) or []) if isinstance(getattr(b, "text", None), str)), None)
        return RawToolResult(bool(getattr(res, "is_error", False)), text, getattr(res, "structured_content", None))


class SdkSessionFactory:
    """Sesión MCP (streamable HTTP) con el bearer del vínculo de escritura. Una sesión por llamada."""

    def __init__(self, url: str = MCP_URL) -> None:
        self._url = url

    def __call__(self, access_token: str) -> AbstractAsyncContextManager[McpSession]:
        return self._open(access_token)

    def _open(self, access_token: str) -> AbstractAsyncContextManager[McpSession]:
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def cm():
            import httpx2
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client

            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {access_token}"}, timeout=20) as hc:
                async with streamable_http_client(self._url, http_client=hc) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        yield _SdkSession(session)

        return cm()


# ------------------------------------------------------------------------------------------------ adaptador
class McpVaultWriter:
    def __init__(self, config: WriteToolsConfig, token: Callable[[], Awaitable[str]], factory: SessionFactory,
                 clock: Callable[[], datetime] | None = None) -> None:
        self._cfg, self._token, self._factory = config, token, factory
        self._clock = clock or (lambda: datetime.now(UTC))

    # --------------------------------------------------------------------------------------- armado de argumentos
    @staticmethod
    def _format_amount(amount: Decimal, schema: Any, param: str) -> Any:
        """Texto «1.00». El monto NUNCA viaja como `float`: un 0.1 + 0.2 binario no es 0.3 y aquí se mueve dinero. Si el
        esquema declara el parámetro como `number`, el cliente MCP no puede emitir un Decimal como número exacto, así que
        no se llama (`WRITE_AMOUNT_TYPE_UNSUPPORTED`). Un `integer` solo se acepta si el monto es entero, sin redondear."""
        props = schema.get("properties") if isinstance(schema, dict) else None
        kind = props.get(param, {}).get("type") if isinstance(props, dict) and isinstance(props.get(param), dict) else None
        exact = amount.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if kind == "number" or (kind == "integer" and exact != exact.to_integral_value()):
            raise WriteNotSent("WRITE_AMOUNT_TYPE_UNSUPPORTED")
        return int(exact) if kind == "integer" else format(exact, "f")

    def _build_args(self, spec: ToolSpec, logical: dict[str, Any], schema: Any = None) -> dict[str, Any]:
        """Forma exacta: una clave por argumento declarado (más constantes), nada de más. Se llama una vez antes de
        conectar (sin esquema, para rechazar) y otra con el esquema real (para dar formato al monto)."""
        unknown = set(logical) - set(spec.args)
        if unknown:
            raise WriteNotSent("WRITE_ARGS_NOT_ALLOWED")
        out: dict[str, Any] = dict(spec.fixed)
        for key, param in spec.args.items():
            if param is None:
                continue
            if key not in logical:
                raise WriteNotSent("WRITE_ARGS_MISSING")
            value = logical[key]
            if isinstance(value, float):
                raise WriteNotSent("WRITE_AMOUNT_TYPE_UNSUPPORTED")
            out[param] = self._format_amount(value, schema, param) if isinstance(value, Decimal) else value
        return out

    def _check_shape(self, spec: ToolSpec, descriptor: ToolDescriptor, args: dict[str, Any]) -> None:
        if schema_sha256(descriptor.input_schema) != spec.schema_sha256:
            raise WriteNotSent("WRITE_SCHEMA_DRIFT")
        schema = descriptor.input_schema if isinstance(descriptor.input_schema, dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required") if isinstance(schema.get("required"), list) else []
        if not set(args) <= set(props) or not set(required) <= set(args):
            raise WriteNotSent("WRITE_ARGS_NOT_ALLOWED")

    # --------------------------------------------------------------------------------------- una llamada, sin reintento
    async def _call(self, name: str, logical: dict[str, Any], parse: Callable[[RawToolResult, ResponseMap], Any],
                    *, role: str | None = None) -> Any:
        spec = next((t for t in self._cfg.tools.values() if t.name == name and (role is None or t.role == role)), None)
        if spec is None or name not in self._cfg.allowed_names:
            raise WriteNotSent("WRITE_TOOL_NOT_ALLOWED")       # sin abrir conexión
        self._build_args(spec, logical)                         # sin abrir conexión: argumentos de más o de menos
        try:
            token = await self._token()
        except WriteNotSent:
            raise
        except Exception:  # noqa: BLE001 — vínculo ausente, vencido o ilegible: no hay llamada
            raise WriteNotSent("WRITE_LINK_MISSING") from None
        stack = AsyncExitStack()
        try:
            try:
                async with asyncio.timeout(OPEN_TIMEOUT_S):
                    session = await stack.enter_async_context(self._factory(token))
                    tools = await session.list_tools()
            except Exception:  # noqa: BLE001 — antes de enviar la llamada: se sabe que no salió nada
                raise WriteNotSent("WRITE_CONNECT_FAILED") from None
            descriptor = next((t for t in tools if t.name == name), None)
            if descriptor is None:
                raise WriteNotSent("WRITE_TOOL_NOT_OFFERED")
            args = self._build_args(spec, logical, descriptor.input_schema)
            self._check_shape(spec, descriptor, args)
            async with asyncio.timeout(CALL_TIMEOUT_S):       # desde aquí, cualquier fallo es ambiguo
                raw = await session.call_tool(name, args)
            return parse(raw, self._cfg.response)               # la respuesta se interpreta antes de cerrar la sesión
        finally:
            try:
                await stack.aclose()
            except BaseException as exc:  # noqa: BLE001 — cerrar no puede borrar un resultado ya obtenido
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                log.debug("belo_write_close_failed %s", type(exc).__name__)

    # --------------------------------------------------------------------------------------- operaciones del puerto
    async def list_vaults(self) -> list[VaultInfo] | None:
        spec = self._cfg.tools["list_vaults"]
        return await self._call(spec.name, {}, lambda raw, _r: _parse_vaults(raw), role="list_vaults")

    async def initiate_deposit(self, *, vault_ref: str, amount: Decimal, currency: str,
                               idempotency_key: str) -> InitiateResult:
        spec = self._cfg.tools["initiate"]
        logical: dict[str, Any] = {"vault_ref": vault_ref, "amount": amount}
        if spec.args.get("currency"):
            logical["currency"] = currency
        if spec.args.get("idempotency_key"):
            logical["idempotency_key"] = idempotency_key
        return await self._call(spec.name, logical, lambda raw, resp: _parse_initiate(raw, resp, self._clock()),
                                role="initiate")

    async def confirm(self, *, operation_ref: str, code: str) -> StatusResult:
        spec = self._cfg.tools.get("confirm")
        if spec is None:
            raise WriteNotSent("WRITE_TOOL_NOT_ALLOWED")
        return await self._call(spec.name, {"operation_ref": operation_ref, "code": code},
                                lambda raw, resp: _parse_status(raw, resp, confirm=True), role="confirm")

    async def get_status(self, *, operation_ref: str) -> StatusResult:
        spec = self._cfg.tools["status"]
        return await self._call(spec.name, {"operation_ref": operation_ref},
                                lambda raw, resp: _parse_status(raw, resp, confirm=False), role="status")


# ------------------------------------------------------------------------------------------------ interpretación
def _payload(raw: RawToolResult) -> Any:
    """JSON de la respuesta con tope de tamaño y profundidad. `Unparseable` si no se puede."""
    if raw.text is not None:
        return decode_limited(raw.text)
    if raw.structured is not None:
        if not structure_depth_ok(raw.structured):
            raise Unparseable("RESPONSE_TOO_DEEP")
        return raw.structured
    raise Unparseable("EMPTY")


def _scalar(value: Any) -> str | int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, Decimal)):
        return int(value) if value == int(value) else None
    return value[:120] if isinstance(value, str) else None


def sanitize(payload: Any, resp: ResponseMap) -> dict:
    """Forma + campos de una lista permitida, con valores escalares recortados. Nunca el cuerpo entero."""
    if not isinstance(payload, dict):
        return {"shape": type(payload).__name__}
    keep = set(_SAFE_KEYS) | {resp.status_field} | set(resp.op_ref_fields)
    out: dict[str, Any] = {k: _scalar(v) for k, v in payload.items() if k in keep and _scalar(v) is not None}
    out["fields"] = sorted(str(k) for k in payload)[:12]
    return out


def _error_code(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in _ERROR_FIELDS:
        v = payload.get(key)
        if isinstance(v, str) and 0 < len(v) <= 80:
            return v
        if isinstance(v, dict) and isinstance(v.get("code"), str):
            return v["code"][:80]
    return None


def _op_ref(payload: dict, resp: ResponseMap) -> str | None:
    for key in resp.op_ref_fields:
        v = payload.get(key)
        if isinstance(v, bool):
            continue
        if isinstance(v, (str, int)) and str(v).strip() and len(str(v)) <= 128:
            return str(v)
    return None


def _status(payload: dict, resp: ResponseMap) -> str | None:
    """Estado mapeado solo desde el campo de estado y con texto EXACTO; si no, None (= unknown)."""
    value = payload.get(resp.status_field)
    return resp.status_map.get(value) if isinstance(value, str) else None


def _expires(payload: dict) -> datetime | None:
    for key in ("expiresAt", "expires_at"):
        v = payload.get(key)
        if isinstance(v, str):
            try:
                dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            except ValueError:
                return None
            return dt if dt.tzinfo else None
    return None


def _parse_initiate(raw: RawToolResult, resp: ResponseMap, now: datetime) -> InitiateResult:
    def unknown(code: str, sanitized: dict | None = None, ref: str | None = None) -> InitiateResult:
        return InitiateResult("unknown", ref, "unknown", "unknown", None, code, sanitized or {})

    try:
        payload = _payload(raw)
    except Unparseable:
        return unknown("UNPARSEABLE")
    clean = sanitize(payload, resp)
    if not isinstance(payload, dict):
        return unknown("UNPARSEABLE", clean)
    code = _error_code(payload)
    ref = _op_ref(payload, resp)
    if raw.is_error:
        if code is not None and code in resp.rejected_error_codes:
            return InitiateResult("rejected", ref, "unknown", "failed", None, code, clean)
        return unknown(code or "TOOL_ERROR", clean, ref)
    mapped = _status(payload, resp)
    if mapped is None:
        return unknown("UNRECOGNIZED_STATUS", clean, ref)
    if mapped == "failed":
        return InitiateResult("rejected", ref, "unknown", "failed", None, code, clean)
    expires = _expires(payload)
    if mapped == "success":
        return InitiateResult("accepted", ref, "none", "success", expires, None, clean)
    by_belo = resp.confirmation_mode == "approve_in_belo"
    if mapped == "awaiting_code" or (mapped == "pending" and by_belo):
        return InitiateResult("accepted", ref, "approve_in_belo" if by_belo else "code_in_elo", "awaiting_code",
                              expires, None, clean)
    return InitiateResult("accepted", ref, "none", "pending", expires, None, clean)    # pending sin segundo factor


def _parse_status(raw: RawToolResult, resp: ResponseMap, *, confirm: bool) -> StatusResult:
    try:
        payload = _payload(raw)
    except Unparseable:
        return StatusResult("unknown", "UNPARSEABLE", {})
    clean = sanitize(payload, resp)
    if not isinstance(payload, dict):
        return StatusResult("unknown", "UNPARSEABLE", clean)
    code = _error_code(payload)
    if raw.is_error:
        if confirm and code is not None and code in resp.rejected_error_codes:
            return StatusResult("awaiting_code", code, clean)       # código rechazado: la operación sigue abierta
        return StatusResult("unknown", code or "TOOL_ERROR", clean)
    mapped = _status(payload, resp)
    if mapped is None:
        return StatusResult("unknown", "UNRECOGNIZED_STATUS", clean)
    return StatusResult(mapped, code if mapped in ("failed", "awaiting_code") else None, clean)


# ------------------------------------------------------------------------------------------------ alcancías
_VAULT_LIST_KEYS = ("vaults", "items", "data", "results", "result")
_REF_KEYS = ("id", "vaultId", "vault_id", "uuid")
_CURRENCY_KEYS = ("currency", "currencyCode", "currency_code", "asset", "symbol")
_BALANCE_KEYS = ("balance", "available", "amount", "total")


def _decimal(raw: Any) -> Decimal | None:
    if isinstance(raw, dict):
        for k in ("amount", "available", "value"):
            if k in raw:
                return _decimal(raw[k])
        return None
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _parse_vaults(raw: RawToolResult) -> list[VaultInfo] | None:
    try:
        payload = _payload(raw)
    except Unparseable:
        return None
    if raw.is_error:
        return None
    items: Any = payload
    if isinstance(payload, dict):
        items = next((payload[k] for k in _VAULT_LIST_KEYS if isinstance(payload.get(k), list)), None)
    if not isinstance(items, list):
        return None
    out: list[VaultInfo] = []
    for item in items:
        if not isinstance(item, dict):
            return None
        ref = next((str(item[k]) for k in _REF_KEYS if isinstance(item.get(k), (str, int)) and str(item[k]).strip()), None)
        cur = next((item[k] for k in _CURRENCY_KEYS if k in item), None)
        if isinstance(cur, dict):
            cur = cur.get("code") or cur.get("symbol")
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        name = next((v for v in (details.get("name"), item.get("name"), item.get("title"), item.get("label"))
                     if isinstance(v, str) and v.strip()), "Alcancía")
        if ref is None or not isinstance(cur, str) or not cur.strip():
            return None                                          # forma desconocida: mejor nada que una alcancía a medias
        balance = next((_decimal(item[k]) for k in _BALANCE_KEYS if k in item), None)
        minor = None if balance is None or balance < 0 else int((balance * 100).to_integral_value(rounding=ROUND_DOWN))
        out.append(VaultInfo(ref, " ".join(name.split())[:80], cur.strip().upper(), minor))
    return out
