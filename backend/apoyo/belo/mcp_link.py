"""Conexión de SOLO LECTURA de un espacio `owner` al MCP de belo (OAuth 2.1, PKCE S256, registro dinámico).

Qué hace: descubre los endpoints en los metadatos publicados (no se inventan), registra el cliente una vez por
`redirect_uri`, arma la URL de autorización, canjea el code por tokens, los guarda CIFRADOS (Fernet) por espacio y
lee saldo, movimientos y alcancías con el bearer. Solo se piden permisos de lectura y solo se llaman herramientas
de lectura: aquí no existe ningún camino que mueva dinero.

Los tokens nunca salen de este módulo hacia la API ni hacia los logs.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from apoyo.domain import iso, parse_iso
from apoyo.domain.sqlite_lock import LockedConnection

from . import mcp_normalize as norm

log = logging.getLogger("apoyo.belo_link")

MCP_URL = "https://b2b.belo.app/mcp"
RESOURCE_METADATA_URL = "https://b2b.belo.app/.well-known/oauth-protected-resource"
SCOPE = "account:read transactions:read vaults:read offline_access"
CLIENT_NAME = "Elo"
PENDING_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(seconds=60)
HTTP_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 25.0
TX_PAGE_SIZE = 100
TX_PAGES_PER_SESSION = 3         # páginas pedidas juntas, en una sola sesión MCP
TX_MAX_PAGES = 12                # tope duro (1.200 movimientos): más allá se avisa en el log y se sigue con lo leído
READ_TOOLS = {"balances": "belo_get_balances", "transactions": "belo_list_transactions", "vaults": "belo_list_vaults"}


class BeloLinkError(Exception):
    """Fallo del flujo OAuth o de la lectura. El mensaje es para el log del servidor, nunca para el cliente."""


class SiteNotEnabled(BeloLinkError):
    """belo rechazó el registro por `invalid_redirect_uri`: todavía no habilita el host de este sitio. Reintentar no sirve."""


class ReauthRequired(BeloLinkError):
    """El refresh_token ya no sirve (revocado/caducado): hay que volver a conectar."""


# ---------------------------------------------------------------------------------------------------- cifrado
class TokenCipher:
    """Fernet con la llave `BELO_TOKEN_KEY`. Un token cifrado con otra llave no se puede leer (se pide reconectar)."""

    def __init__(self, key: str) -> None:
        self._f = Fernet(key.encode())

    @staticmethod
    def build(key: str) -> TokenCipher | None:
        """None si la llave falta o no es una llave Fernet válida (la función queda apagada, nunca a medias)."""
        if not key.strip():
            return None
        try:
            return TokenCipher(key.strip())
        except (ValueError, TypeError):
            log.error("BELO_TOKEN_KEY no es una llave Fernet válida: la conexión con belo queda apagada")
            return None

    def encrypt(self, data: dict) -> str:
        return self._f.encrypt(json.dumps(data).encode()).decode()

    def decrypt(self, blob: str) -> dict:
        try:
            return json.loads(self._f.decrypt(blob.encode()))
        except (InvalidToken, ValueError):
            raise BeloLinkError("no pude descifrar el vínculo guardado") from None


# ---------------------------------------------------------------------------------------------------- almacén
_SCHEMA = """
CREATE TABLE IF NOT EXISTS belo_oauth_client (redirect_uri TEXT PRIMARY KEY, client_id TEXT NOT NULL,
  created_at TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS belo_oauth_pending (state_hash TEXT PRIMARY KEY, space_id TEXT NOT NULL,
  verifier_enc TEXT NOT NULL, nonce_hash TEXT NOT NULL, redirect_uri TEXT NOT NULL, expires_at TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS belo_link (space_id TEXT PRIMARY KEY, tokens_enc TEXT NOT NULL,
  updated_at TEXT NOT NULL) STRICT;
"""


def _oauth_error_code(r: httpx.Response) -> str | None:
    """Solo el campo `error` de una respuesta de error OAuth; el resto del cuerpo se descarta (no se guarda ni se loguea)."""
    try:
        data = r.json()
    except ValueError:
        return None
    code = data.get("error") if isinstance(data, dict) else None
    return code if isinstance(code, str) else None


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Pending:
    space_id: str
    verifier: str
    redirect_uri: str


class LinkStore:
    """Archivo sqlite propio (fuera del registro): el client_id, los `state` en vuelo y los tokens cifrados."""

    def __init__(self, path: str, cipher: TokenCipher) -> None:
        raw = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.conn = LockedConnection(raw)
        self.conn.executescript(_SCHEMA)
        self._cipher = cipher

    def client_id(self, redirect_uri: str) -> str | None:
        row = self.conn.execute("SELECT client_id FROM belo_oauth_client WHERE redirect_uri=?", (redirect_uri,)).fetchone()
        return row["client_id"] if row else None

    def save_client(self, redirect_uri: str, client_id: str, now: datetime) -> None:
        self.conn.execute("INSERT OR REPLACE INTO belo_oauth_client VALUES(?,?,?)", (redirect_uri, client_id, iso(now)))

    def put_pending(self, state: str, nonce: str, p: Pending, now: datetime) -> None:
        with self.conn.lock:
            self.conn.execute("DELETE FROM belo_oauth_pending WHERE expires_at < ?", (iso(now),))
            self.conn.execute(
                "INSERT INTO belo_oauth_pending VALUES(?,?,?,?,?,?)",
                (_h(state), p.space_id, self._cipher.encrypt({"v": p.verifier}), _h(nonce), p.redirect_uri,
                 iso(now + PENDING_TTL)))

    def pop_pending(self, state: str, nonce: str, now: datetime) -> Pending | None:
        """De un solo uso: el `state` se consume aunque la comprobación falle."""
        with self.conn.lock:
            row = self.conn.execute("SELECT * FROM belo_oauth_pending WHERE state_hash=?", (_h(state),)).fetchone()
            if row is None:
                return None
            self.conn.execute("DELETE FROM belo_oauth_pending WHERE state_hash=?", (_h(state),))
        if parse_iso(row["expires_at"]) < now or not secrets.compare_digest(row["nonce_hash"], _h(nonce)):
            return None
        return Pending(row["space_id"], self._cipher.decrypt(row["verifier_enc"])["v"], row["redirect_uri"])

    def save_tokens(self, space_id: str, tokens: dict, now: datetime) -> None:
        """`tokens` lleva además `client_id` y `redirect_uri`: el vínculo recuerda con qué cliente se obtuvo y se renueva
        con ese mismo. Va todo dentro del blob cifrado, así el esquema de la tabla no cambia."""
        self.conn.execute("INSERT OR REPLACE INTO belo_link VALUES(?,?,?)",
                          (space_id, self._cipher.encrypt(tokens), iso(now)))

    def tokens(self, space_id: str) -> dict | None:
        row = self.conn.execute("SELECT tokens_enc FROM belo_link WHERE space_id=?", (space_id,)).fetchone()
        return self._cipher.decrypt(row["tokens_enc"]) if row else None

    def has_link(self, space_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM belo_link WHERE space_id=?", (space_id,)).fetchone() is not None

    def delete_link(self, space_id: str) -> None:
        self.conn.execute("DELETE FROM belo_link WHERE space_id=?", (space_id,))


# ---------------------------------------------------------------------------------------------------- OAuth
@dataclass(frozen=True)
class Endpoints:
    resource: str
    authorize: str
    token: str
    register: str


def _https(url: Any) -> str:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise BeloLinkError("los metadatos de OAuth traen un endpoint que no es https")
    return url


class BeloOAuth:
    def __init__(self, store: LinkStore, clock: Callable[[], datetime],
                 http_factory: Callable[[], httpx.AsyncClient] | None = None,
                 metadata_url: str = RESOURCE_METADATA_URL) -> None:
        self._store, self._clock, self._metadata_url = store, clock, metadata_url
        self._http = http_factory or (lambda: httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_S, follow_redirects=False, headers={"User-Agent": "Elo/1.0"}))
        self._endpoints: tuple[Endpoints, datetime] | None = None

    async def endpoints(self) -> Endpoints:
        """Los endpoints salen de los metadatos del recurso y del servidor de autorización (cacheados 10 min)."""
        now = self._clock()
        if self._endpoints and now - self._endpoints[1] < timedelta(minutes=10):
            return self._endpoints[0]
        async with self._http() as http:
            rm = await self._get_json(http, self._metadata_url)
            servers = rm.get("authorization_servers")
            if not isinstance(servers, list) or not servers:
                raise BeloLinkError("el recurso no declara servidor de autorización")
            issuer = _https(servers[0]).rstrip("/")
            am = await self._get_json(http, f"{issuer}/.well-known/oauth-authorization-server")
        if "S256" not in (am.get("code_challenge_methods_supported") or ["S256"]):
            raise BeloLinkError("el servidor de autorización no admite PKCE S256")
        ep = Endpoints(resource=str(rm.get("resource") or "https://b2b.belo.app").rstrip("/"),
                       authorize=_https(am.get("authorization_endpoint")), token=_https(am.get("token_endpoint")),
                       register=_https(am.get("registration_endpoint")))
        self._endpoints = (ep, now)
        return ep

    @staticmethod
    async def _get_json(http: httpx.AsyncClient, url: str) -> dict:
        r = await http.get(url, headers={"Accept": "application/json"})
        if r.status_code != 200:
            raise BeloLinkError(f"metadatos de OAuth: HTTP {r.status_code}")
        data = r.json()
        if not isinstance(data, dict):
            raise BeloLinkError("metadatos de OAuth con forma inesperada")
        return data

    async def client_id(self, redirect_uri: str) -> str:
        """Registro dinámico (DCR): una vez por `redirect_uri` y por instancia; el client_id queda guardado."""
        known = self._store.client_id(redirect_uri)
        if known:
            return known
        ep = await self.endpoints()
        body = {"client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE}
        async with self._http() as http:
            r = await http.post(ep.register, json=body, headers={"Accept": "application/json"})
        if r.status_code == 400 and _oauth_error_code(r) == "invalid_redirect_uri":
            raise SiteNotEnabled("registro del cliente: invalid_redirect_uri")
        if r.status_code not in (200, 201):
            raise BeloLinkError(f"registro del cliente: HTTP {r.status_code}")
        cid = r.json().get("client_id")
        if not isinstance(cid, str) or not cid:
            raise BeloLinkError("el registro del cliente no devolvió client_id")
        self._store.save_client(redirect_uri, cid, self._clock())
        return cid

    async def authorize_url(self, redirect_uri: str, state: str, challenge: str) -> str:
        ep = await self.endpoints()
        query = urlencode({"response_type": "code", "client_id": await self.client_id(redirect_uri),
                           "redirect_uri": redirect_uri, "scope": SCOPE, "state": state,
                           "code_challenge": challenge, "code_challenge_method": "S256", "resource": ep.resource})
        return f"{ep.authorize}?{query}"

    async def exchange_code(self, redirect_uri: str, code: str, verifier: str) -> dict:
        """Tokens más el `client_id` y el `redirect_uri` con que se obtuvieron."""
        ep = await self.endpoints()
        cid = await self.client_id(redirect_uri)
        tokens = await self._token_request(ep, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": cid, "code_verifier": verifier, "resource": ep.resource})
        return {**tokens, "client_id": cid, "redirect_uri": redirect_uri}

    async def refresh(self, client_id: str, refresh_token: str) -> dict:
        """Renueva con el cliente con que se obtuvo el vínculo (no con el registrado para esta instancia)."""
        ep = await self.endpoints()
        return await self._token_request(ep, {
            "grant_type": "refresh_token", "refresh_token": refresh_token,
            "client_id": client_id, "resource": ep.resource}, keep_refresh=refresh_token)

    async def _token_request(self, ep: Endpoints, form: dict, keep_refresh: str | None = None) -> dict:
        async with self._http() as http:
            r = await http.post(ep.token, data=form, headers={"Accept": "application/json"})
        if r.status_code >= 400:
            err = ""
            try:
                err = str(r.json().get("error", ""))
            except ValueError:
                pass
            if form["grant_type"] == "refresh_token" and (err == "invalid_grant" or r.status_code in (400, 401)):
                raise ReauthRequired("refresh_token rechazado")
            raise BeloLinkError(f"token endpoint: HTTP {r.status_code} {err[:40]}")
        data = r.json()
        access = data.get("access_token")
        if not isinstance(access, str) or not access:
            raise BeloLinkError("el token endpoint no devolvió access_token")
        try:
            expires_in = int(data.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600
        return {"access_token": access, "refresh_token": data.get("refresh_token") or keep_refresh,
                "expires_at": iso(self._clock() + timedelta(seconds=max(expires_in, 60))),
                "scope": str(data.get("scope") or SCOPE)}


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


# ---------------------------------------------------------------------------------------------------- lectura MCP
class ToolFailure:
    """Una herramienta devolvió error: la sección queda vacía, el resto se muestra."""


class McpReader(Protocol):
    async def call_tools(self, access_token: str, calls: list[tuple[str, dict]]) -> list[Any]:
        """Un resultado por llamada (JSON ya decodificado, o `ToolFailure`). Lanza si no se pudo ni abrir la sesión."""


class SdkMcpReader:
    """Cliente MCP (streamable HTTP) con el bearer del espacio. Solo se le pasan nombres de herramientas de lectura."""

    def __init__(self, url: str = MCP_URL) -> None:
        self._url = url

    async def call_tools(self, access_token: str, calls: list[tuple[str, dict]]) -> list[Any]:
        import httpx2
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        allowed = set(READ_TOOLS.values())
        if any(name not in allowed for name, _ in calls):
            raise BeloLinkError("herramienta fuera de la lista de lectura")
        out: list[Any] = []
        async with asyncio.timeout(READ_TIMEOUT_S):
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {access_token}"}, timeout=20) as hc:
                async with streamable_http_client(self._url, http_client=hc) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        for name, args in calls:
                            try:
                                out.append(_decode(await session.call_tool(name, args)))
                            except Exception:  # noqa: BLE001 — una sección que falla no tumba las demás
                                out.append(ToolFailure())
        return out


def _shape(payload: Any) -> str:
    """Solo la forma (tipos y nombres de campo), jamás valores: sirve para diagnosticar sin filtrar datos del usuario."""
    if isinstance(payload, dict):
        return f"dict{sorted(str(k) for k in payload)[:12]}"
    if isinstance(payload, list):
        return f"list[{len(payload)}]" + (_shape(payload[0]) if payload else "")
    return type(payload).__name__


def _decode(result: Any) -> Any:
    """Contenido de la herramienta -> JSON. Los números con decimales se leen como Decimal, nunca como float."""
    if getattr(result, "is_error", False):
        return ToolFailure()
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            try:
                return json.loads(text, parse_float=Decimal)
            except ValueError:
                continue
    structured = getattr(result, "structured_content", None)
    return structured if structured is not None else ToolFailure()


# ---------------------------------------------------------------------------------------------------- servicio
class BeloLink:
    def __init__(self, store: LinkStore, oauth: BeloOAuth, reader: McpReader, clock: Callable[[], datetime],
                 redirect_uri: str) -> None:
        self.store, self.oauth, self.reader, self._clock, self.redirect_uri = store, oauth, reader, clock, redirect_uri
        self._locks: dict[str, asyncio.Lock] = {}

    async def start(self, space_id: str) -> tuple[str, str]:
        """(URL de autorización, nonce para la cookie del navegador que inicia el flujo)."""
        verifier, challenge = pkce_pair()
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        url = await self.oauth.authorize_url(self.redirect_uri, state, challenge)
        self.store.put_pending(state, nonce, Pending(space_id, verifier, self.redirect_uri), self._clock())
        return url, nonce

    async def complete(self, state: str, nonce: str, code: str) -> str:
        """Canjea el code y guarda los tokens cifrados. Devuelve el espacio al que quedó ligado el `state`."""
        pending = self.store.pop_pending(state, nonce, self._clock())
        if pending is None:
            raise BeloLinkError("state desconocido, vencido o de otro navegador")
        tokens = await self.oauth.exchange_code(pending.redirect_uri, code, pending.verifier)
        if not tokens.get("refresh_token"):
            log.warning("belo no devolvió refresh_token: el vínculo durará lo que dure el access_token")
        self.store.save_tokens(pending.space_id, tokens, self._clock())
        return pending.space_id

    def disconnect(self, space_id: str) -> None:
        self.store.delete_link(space_id)

    def is_connected(self, space_id: str) -> bool:
        return self.store.has_link(space_id)

    async def _access_token(self, space_id: str, *, force_refresh: bool = False) -> str:
        async with self._locks.setdefault(space_id, asyncio.Lock()):
            tokens = self.store.tokens(space_id)
            if tokens is None:
                raise ReauthRequired("sin vínculo")
            due = parse_iso(tokens["expires_at"]) - REFRESH_MARGIN <= self._clock()
            if force_refresh or due:
                if not tokens.get("refresh_token"):
                    self.store.delete_link(space_id)
                    raise ReauthRequired("sin refresh_token")
                # Un vínculo sin cliente guardado se obtuvo con el de esta instancia.
                redirect_uri = tokens.get("redirect_uri") or self.redirect_uri
                client_id = tokens.get("client_id") or await self.oauth.client_id(redirect_uri)
                try:
                    fresh = await self.oauth.refresh(client_id, tokens["refresh_token"])
                except ReauthRequired:
                    self.store.delete_link(space_id)
                    raise
                tokens = {**fresh, "client_id": client_id, "redirect_uri": redirect_uri}
                self.store.save_tokens(space_id, tokens, self._clock())
            return tokens["access_token"]

    async def _read(self, space_id: str, calls: list[tuple[str, dict]]) -> list[Any]:
        token = await self._access_token(space_id)
        try:
            return await self.reader.call_tools(token, calls)
        except ReauthRequired:
            raise
        except Exception:  # noqa: BLE001 — puede ser un access_token revocado: se renueva una vez y se reintenta
            token = await self._access_token(space_id, force_refresh=True)
            return await self.reader.call_tools(token, calls)

    async def summary(self, space_id: str) -> dict:
        """Saldo por moneda, últimos 10 movimientos y alcancías, ya normalizados. `ReauthRequired` si hay que reconectar."""
        bal, txs, vaults = await self._read(space_id, [
            (READ_TOOLS["balances"], {}), (READ_TOOLS["transactions"], {"limit": norm.MAX_TRANSACTIONS}),
            (READ_TOOLS["vaults"], {})])
        balances = None if isinstance(bal, ToolFailure) else norm.balances(bal)
        if balances is None:
            log.warning("belo_shape balances no reconocido: %s", _shape(bal))
            raise BeloLinkError("belo_get_balances falló o devolvió una forma desconocida")
        partial = isinstance(txs, ToolFailure) or isinstance(vaults, ToolFailure)
        return {"connected": True, "read_only": True, "partial": partial,
                "balances": balances,
                "transactions": [] if isinstance(txs, ToolFailure) else norm.transactions(txs),
                "vaults": [] if isinstance(vaults, ToolFailure) else norm.vaults(vaults)}

    async def balances(self, space_id: str) -> list[dict]:
        """Saldo por moneda, normalizado (`[{currency, available}]`). Lanza si la herramienta falla o no se reconoce."""
        (bal,) = await self._read(space_id, [(READ_TOOLS["balances"], {})])
        rows = None if isinstance(bal, ToolFailure) else norm.balances(bal)
        if rows is None:
            log.warning("belo_shape balances no reconocido: %s", _shape(bal))
            raise BeloLinkError("belo_get_balances falló o devolvió una forma desconocida")
        return rows

    async def movements_since(self, space_id: str, since: datetime) -> norm.MovementBatch:
        """Todos los movimientos desde `since` (ISO-8601), página a página, ya clasificados. Solo lectura.

        Las páginas se piden de a `TX_PAGES_PER_SESSION` en una sesión. Se termina en la primera que viene vacía, que
        falla (después de la primera) o que no trae ningún id nuevo (el servidor ignoró `page`): así no depende de
        cuántos registros admite por página. Si falla la primera página, lanza."""
        out, seen, page = norm.MovementBatch(), set(), 1
        while page <= TX_MAX_PAGES:
            numbers = list(range(page, min(page + TX_PAGES_PER_SESSION, TX_MAX_PAGES + 1)))
            results = await self._read(space_id, [
                (READ_TOOLS["transactions"], {"from": iso(since), "limit": TX_PAGE_SIZE, "page": n}) for n in numbers])
            finished = False
            for n, res in zip(numbers, results):
                if isinstance(res, ToolFailure):
                    if n == 1:
                        raise BeloLinkError("belo_list_transactions falló")
                    finished = True
                    break
                batch = norm.movements(res)
                if not batch.seen_ids - seen:
                    finished = True
                    break
                seen |= batch.seen_ids
                out.seen_ids |= batch.seen_ids
                out.movements += batch.movements
                out.unknown_types |= batch.unknown_types
                out.ignored_currencies |= batch.ignored_currencies
            if finished:
                return out
            page = numbers[-1] + 1
        log.warning("belo_movements_truncated pages=%d", TX_MAX_PAGES)
        return out
