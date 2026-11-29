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
import re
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

from apoyo.domain import READ_CAPABILITIES, CapabilitySet, WalletCapabilities, iso, parse_iso
from apoyo.domain.purge import purge_rows
from apoyo.domain.sqlite_lock import LockedConnection

from . import mcp_normalize as norm

log = logging.getLogger("apoyo.belo_link")

MCP_URL = "https://b2b.belo.app/mcp"
RESOURCE_METADATA_URL = "https://b2b.belo.app/.well-known/oauth-protected-resource"
SCOPE = "account:read transactions:read vaults:read contacts:read deposits:read offline_access"
CLIENT_NAME = "Elo"
PENDING_TTL = timedelta(minutes=10)
WRITE_STATE_PREFIX = "w."                  # el `state` del flujo de escritura: no se confunde con el de lectura
PASTE_PENDING_TTL = timedelta(minutes=5)   # sin cookie que ate el navegador, la ventana para engañar a alguien es más corta
WRITE_PENDING_TTL = timedelta(minutes=5)   # el permiso de escritura caduca igual en los dos modos
REFRESH_MARGIN = timedelta(seconds=60)
HTTP_TIMEOUT_S = 15.0
READ_TIMEOUT_S = 25.0
TX_PAGE_SIZE = 100
TX_PAGES_PER_SESSION = 3         # páginas pedidas juntas, en una sola sesión MCP
TX_MAX_PAGES = 12                # tope duro (1.200 movimientos): más allá se avisa en el log y se sigue con lo leído
READ_TOOLS = {
    "balances": "belo_get_balances", "transactions": "belo_list_transactions", "transaction": "belo_get_transaction",
    "vaults": "belo_list_vaults", "vault": "belo_get_vault", "contacts": "belo_list_contacts",
    "contact": "belo_get_contact", "deposit_addresses": "belo_get_deposit_addresses",
}
# Permiso que pide cada herramienta que no es de las tres primeras (las que ya tenía todo vínculo).
TOOL_SCOPES = {"vault": "vaults:read", "contacts": "contacts:read", "contact": "contacts:read",
               "deposit_addresses": "deposits:read", "transaction": "transactions:read"}
# Qué capacidad de billetera da cada permiso del vínculo. El vínculo es de lectura: ningún permiso aquí da `transfer`,
# `swap` ni `write_vault_deposit` (las escrituras viven en el vínculo de escritura, aparte).
SCOPE_CAPABILITIES: dict[str, frozenset[WalletCapabilities]] = {
    "account:read": frozenset({WalletCapabilities.READ_BALANCES}),
    "transactions:read": frozenset({WalletCapabilities.READ_TRANSACTIONS}),
    "vaults:read": frozenset({WalletCapabilities.READ_VAULTS, WalletCapabilities.READ_VAULT_YIELDS}),
    "contacts:read": frozenset({WalletCapabilities.READ_CONTACTS}),
    "deposits:read": frozenset({WalletCapabilities.READ_DEPOSIT_ADDRESSES}),
}


def capabilities_from_scopes(granted: set[str] | None) -> CapabilitySet:
    """Capacidades de lectura que dan los permisos concedidos. Sin permisos guardados (`None`) se asume el conjunto
    pedido al conectar, igual que `_require`: se intenta y la respuesta de belo dice lo que falta."""
    if granted is None:
        return READ_CAPABILITIES
    return frozenset().union(*(caps for scope, caps in SCOPE_CAPABILITIES.items() if scope in granted))


# Verdadero mientras ningún permiso pedido escriba: lo que la pantalla puede afirmar sobre el acceso que se concede.
READ_ONLY_SCOPE = not any(":write" in s for s in SCOPE.split())
DEPOSIT_CURRENCIES = ("USDT", "USDC")
_DENIED_RE = re.compile(r"permission|scope|forbidden|unauthori[sz]ed|insufficient|access denied|unknown tool|no such tool"
                        r"|invalid tool|tool.{0,30}not (?:found|available)", re.IGNORECASE)


class BeloLinkError(Exception):
    """Fallo del flujo OAuth o de la lectura. El mensaje es para el log del servidor, nunca para el cliente."""


class SiteNotEnabled(BeloLinkError):
    """belo rechazó el registro por `invalid_redirect_uri`: todavía no habilita el host de este sitio. Reintentar no sirve."""


class StateInvalid(BeloLinkError):
    """El `state` no existe, venció, ya se usó o es de otro espacio."""


class PermissionMissing(BeloLinkError):
    """El vínculo no tiene el permiso que pide la herramienta (se vinculó antes de pedirlo): hay que reconectar."""

    def __init__(self, scope: str) -> None:
        super().__init__(f"falta el permiso {scope}")
        self.scope = scope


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
CREATE TABLE IF NOT EXISTS belo_paste_identity (space_id TEXT PRIMARY KEY, email_hash TEXT NOT NULL,
  updated_at TEXT NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS belo_identity (space_id TEXT PRIMARY KEY, belotag TEXT NOT NULL,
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


def email_hash(email: str, salt: str) -> str:
    """Huella con sal del email en minúsculas: es lo único que se guarda de él (nunca el texto) y nunca va al log."""
    return _h(f"{salt}:belo-paste:{email.strip().lower()}")


@dataclass(frozen=True)
class Pending:
    space_id: str
    verifier: str
    redirect_uri: str
    scope: str | None = None      # solo el flujo de ESCRITURA: los permisos con que se pidió (viajan cifrados con el verifier)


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

    def put_pending(self, state: str, nonce: str, p: Pending, now: datetime, ttl: timedelta = PENDING_TTL) -> None:
        with self.conn.lock:
            self.conn.execute("DELETE FROM belo_oauth_pending WHERE expires_at < ?", (iso(now),))
            self.conn.execute(
                "INSERT INTO belo_oauth_pending VALUES(?,?,?,?,?,?)",
                (_h(state), p.space_id, self._cipher.encrypt({"v": p.verifier, "scope": p.scope}), _h(nonce),
                 p.redirect_uri, iso(now + ttl)))

    def pop_pending(self, state: str, nonce: str, now: datetime) -> Pending | None:
        """De un solo uso: el `state` se consume aunque la comprobación falle."""
        with self.conn.lock:
            row = self.conn.execute("SELECT * FROM belo_oauth_pending WHERE state_hash=?", (_h(state),)).fetchone()
            if row is None:
                return None
            self.conn.execute("DELETE FROM belo_oauth_pending WHERE state_hash=?", (_h(state),))
        if parse_iso(row["expires_at"]) < now or not secrets.compare_digest(row["nonce_hash"], _h(nonce)):
            return None
        return self._pending_of(row)

    def pop_pending_for_space(self, state: str, space_id: str, now: datetime) -> Pending | None:
        """Como `pop_pending`, para el modo de dirección pegada: ese `state` lo liga la sesión (el espacio que lo pide),
        no una cookie del navegador. El `state` de otro espacio se rechaza sin consumirlo: pedirlo no lo gasta."""
        with self.conn.lock:
            row = self.conn.execute("SELECT * FROM belo_oauth_pending WHERE state_hash=?", (_h(state),)).fetchone()
            if row is None or row["space_id"] != space_id:
                return None
            self.conn.execute("DELETE FROM belo_oauth_pending WHERE state_hash=?", (_h(state),))
        if parse_iso(row["expires_at"]) < now:
            return None
        return self._pending_of(row)

    def _pending_of(self, row) -> Pending:
        blob = self._cipher.decrypt(row["verifier_enc"])
        return Pending(row["space_id"], blob["v"], row["redirect_uri"], blob.get("scope"))

    def save_tokens(self, space_id: str, tokens: dict, now: datetime) -> None:
        """`tokens` lleva además `client_id` y `redirect_uri`: el vínculo recuerda con qué cliente se obtuvo y se renueva
        con ese mismo. Va todo dentro del blob cifrado, así el esquema de la tabla no cambia."""
        self.conn.execute("INSERT OR REPLACE INTO belo_link VALUES(?,?,?)",
                          (space_id, self._cipher.encrypt(tokens), iso(now)))

    def tokens(self, space_id: str) -> dict | None:
        row = self.conn.execute("SELECT tokens_enc FROM belo_link WHERE space_id=?", (space_id,)).fetchone()
        return self._cipher.decrypt(row["tokens_enc"]) if row else None

    def set_email_hash(self, space_id: str, digest: str | None, now: datetime) -> None:
        """Huella del email verificado con que entró la persona; `None` (email ausente o sin verificar) la borra."""
        if digest is None:
            self.conn.execute("DELETE FROM belo_paste_identity WHERE space_id=?", (space_id,))
        else:
            self.conn.execute("INSERT OR REPLACE INTO belo_paste_identity VALUES(?,?,?)", (space_id, digest, iso(now)))

    def email_hash_of(self, space_id: str) -> str | None:
        row = self.conn.execute("SELECT email_hash FROM belo_paste_identity WHERE space_id=?", (space_id,)).fetchone()
        return row["email_hash"] if row else None

    def has_link(self, space_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM belo_link WHERE space_id=?", (space_id,)).fetchone() is not None

    def delete_link(self, space_id: str) -> None:
        with self.conn.lock:
            self.conn.execute("DELETE FROM belo_link WHERE space_id=?", (space_id,))
            self.conn.execute("DELETE FROM belo_identity WHERE space_id=?", (space_id,))   # lo leído de esa cuenta se va con el vínculo

    def save_belotag(self, space_id: str, belotag: str, now: datetime) -> None:
        """El belotag de la cuenta vinculada (un identificador público, no un secreto), guardado junto al vínculo."""
        self.conn.execute("INSERT OR REPLACE INTO belo_identity VALUES(?,?,?)", (space_id, belotag, iso(now)))

    def belotag_of(self, space_id: str) -> str | None:
        row = self.conn.execute("SELECT belotag FROM belo_identity WHERE space_id=?", (space_id,)).fetchone()
        return row["belotag"] if row else None

    def purge_space(self, space_id: str) -> dict[str, int]:
        """Borrado de cuenta: el vínculo con sus tokens, la huella del email y los `state` OAuth en vuelo del espacio."""
        s = (space_id,)
        return purge_rows(self.conn, [("belo_link", "space_id=?", s), ("belo_paste_identity", "space_id=?", s),
                                      ("belo_oauth_pending", "space_id=?", s)])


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
                 metadata_url: str = RESOURCE_METADATA_URL, fixed_client_id: str = "", client_secret: str = "",
                 use_fixed_client: bool = True) -> None:
        """`fixed_client_id` / `client_secret`: el cliente que belo entregó al aprobar la aplicación; con `use_fixed_client`,
        se usa en vez del registro dinámico para conexiones NUEVAS (en modo pegar, no). El secreto solo se manda al endpoint de
        tokens y solo con ese mismo cliente, también al renovar un vínculo que ya se hizo con él."""
        self._store, self._clock, self._metadata_url = store, clock, metadata_url
        self._fixed_client_id, self._client_secret = fixed_client_id.strip(), client_secret.strip()
        self._use_fixed = use_fixed_client
        self._http = http_factory or (lambda: httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_S, follow_redirects=False, headers={"User-Agent": "Elo/1.0"}))
        self._endpoints: tuple[Endpoints, datetime] | None = None

    @property
    def fixed_client_id(self) -> str:
        return self._fixed_client_id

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

    async def client_id(self, redirect_uri: str, *, scope: str = SCOPE, purpose: str = "read") -> str:
        """Con cliente fijo (`BELO_CLIENT_ID`), ese. Si no, registro dinámico (DCR): una vez por `redirect_uri` y por instancia
        (cambiar el redirect registra un cliente nuevo solo); el client_id queda guardado. El cliente de ESCRITURA es otro (`purpose="write"`), registrado con sus propios permisos y guardado aparte: nunca se mezcla con el de lectura."""
        if self._fixed_client_id and self._use_fixed:
            return self._fixed_client_id
        key = redirect_uri if purpose == "read" else f"{purpose}:{scope}|{redirect_uri}"
        known = self._store.client_id(key)
        if known:
            return known
        ep = await self.endpoints()
        body = {"client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": scope}
        async with self._http() as http:
            r = await http.post(ep.register, json=body, headers={"Accept": "application/json"})
        if r.status_code == 400 and _oauth_error_code(r) == "invalid_redirect_uri":
            raise SiteNotEnabled("registro del cliente: invalid_redirect_uri")
        if r.status_code not in (200, 201):
            raise BeloLinkError(f"registro del cliente: HTTP {r.status_code}")
        cid = r.json().get("client_id")
        if not isinstance(cid, str) or not cid:
            raise BeloLinkError("el registro del cliente no devolvió client_id")
        self._store.save_client(key, cid, self._clock())
        return cid

    async def authorize_url(self, redirect_uri: str, state: str, challenge: str, *, scope: str = SCOPE,
                            purpose: str = "read") -> str:
        ep = await self.endpoints()
        query = urlencode({"response_type": "code",
                           "client_id": await self.client_id(redirect_uri, scope=scope, purpose=purpose),
                           "redirect_uri": redirect_uri, "scope": scope, "state": state,
                           "code_challenge": challenge, "code_challenge_method": "S256", "resource": ep.resource})
        return f"{ep.authorize}?{query}"

    async def exchange_code(self, redirect_uri: str, code: str, verifier: str, *, scope: str = SCOPE,
                            purpose: str = "read") -> dict:
        """Tokens más el `client_id` y el `redirect_uri` con que se obtuvieron. En el flujo de escritura, si belo no informa
        el permiso concedido, el resultado trae `scope` vacío (nunca se asume lo pedido) y quien guarda lo rechaza."""
        ep = await self.endpoints()
        cid = await self.client_id(redirect_uri, scope=scope, purpose=purpose)
        tokens = await self._token_request(ep, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": cid, "code_verifier": verifier, "resource": ep.resource},
            default_scope=SCOPE if purpose == "read" else "")
        return {**tokens, "client_id": cid, "redirect_uri": redirect_uri}

    async def refresh(self, client_id: str, refresh_token: str, scope: str | None = None) -> dict:
        """Renueva con el cliente con que se obtuvo el vínculo (no con el registrado para esta instancia). Si belo no
        repite los permisos en la respuesta, el vínculo conserva los que ya tenía (`scope`)."""
        ep = await self.endpoints()
        return await self._token_request(ep, {
            "grant_type": "refresh_token", "refresh_token": refresh_token,
            "client_id": client_id, "resource": ep.resource}, keep_refresh=refresh_token, default_scope=scope or SCOPE)

    async def _token_request(self, ep: Endpoints, form: dict, keep_refresh: str | None = None,
                             default_scope: str = SCOPE) -> dict:
        if self._client_secret and self._fixed_client_id and form.get("client_id") == self._fixed_client_id:
            form = {**form, "client_secret": self._client_secret}
        async with self._http() as http:
            r = await http.post(ep.token, data=form, headers={"Accept": "application/json"})
        if r.status_code >= 400:
            err = ""
            try:
                err = str(r.json().get("error", ""))
            except ValueError:
                pass
            # Solo `invalid_grant` dice que el refresh_token ya no sirve. Cualquier otro 4xx o 5xx puede ser un fallo
            # pasajero de belo: se conserva el vínculo y se vuelve a intentar en la próxima lectura.
            if form["grant_type"] == "refresh_token" and err == "invalid_grant":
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
                "scope": str(data.get("scope") or default_scope)}


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


# ---------------------------------------------------------------------------------------------------- lectura MCP
class ToolFailure:
    """Una herramienta devolvió error: la sección queda vacía, el resto se muestra. `denied`: el error dice que falta
    un permiso (o que la herramienta no está disponible para este vínculo)."""

    def __init__(self, denied: bool = False) -> None:
        self.denied = denied


def _looks_denied(text: str) -> bool:
    return bool(_DENIED_RE.search(text[:500]))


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
                            except Exception as exc:  # noqa: BLE001 — una sección que falla no tumba las demás
                                out.append(ToolFailure(denied=_looks_denied(str(exc))))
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
        texts = [t for t in (getattr(b, "text", None) for b in getattr(result, "content", None) or []) if isinstance(t, str)]
        return ToolFailure(denied=any(_looks_denied(t) for t in texts))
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
def _no_movements(mine: list[Any]) -> bool:
    """La lectura de esta cuenta salió bien y no tiene ningún movimiento: no hay huella con qué comparar."""
    if len(mine) != 2 or any(isinstance(p, ToolFailure) for p in mine):
        return False
    return not [t for t in norm.transactions(mine[1]) if t["id"]]


def _same_account(mine: list[Any], theirs: list[Any]) -> bool:
    """Huella de cuenta: mismos saldos por moneda y movimientos recientes que coinciden (se tolera uno nuevo entre las dos
    lecturas). Sin movimientos en alguna de las dos no hay con qué comparar: no."""
    if len(mine) != 2 or len(theirs) != 2 or any(isinstance(p, ToolFailure) for p in (*mine, *theirs)):
        return False
    books = [norm.balances(p[0]) for p in (mine, theirs)]
    if books[0] is None or books[1] is None or books[0] != books[1]:
        return False
    ids = [{t["id"] for t in norm.transactions(p[1]) if t["id"]} for p in (mine, theirs)]
    return bool(ids[0] and ids[1] and ids[0] & ids[1]) and len(ids[0] ^ ids[1]) <= 2


class BeloLink:
    def __init__(self, store: LinkStore, oauth: BeloOAuth, reader: McpReader, clock: Callable[[], datetime],
                 redirect_uri: str, paste_mode: bool = False, paste_allowed_hashes: frozenset[str] = frozenset(),
                 write_allowed_hashes: frozenset[str] = frozenset(), email_salt: str = "",
                 write_open_to_all: bool = False) -> None:
        """`paste_mode`: `redirect_uri` es el loopback registrado y la vuelta la pega la persona (`complete_pasted`).
        `paste_allowed_hashes`: huellas de los emails a los que se ofrece; vacío = todas las cuentas.
        `write_allowed_hashes`: huellas de los emails con permiso de escritura; vacío = nadie. Es una lista aparte: abrir
        la lectura a todos no abre la escritura. Con `BELO_WRITE_ALLOWED_EMAILS` sin definir, `build_belo_link` le pasa
        la lista de `LOOPBACK_PASTE_ALLOWED_EMAILS`. `write_open_to_all`: `BELO_WRITE_ALLOWED_EMAILS=*`, toda cuenta con
        email verificado."""
        self.store, self.oauth, self.reader, self._clock, self.redirect_uri = store, oauth, reader, clock, redirect_uri
        self.paste_mode, self._paste_allowed, self._email_salt = paste_mode, paste_allowed_hashes, email_salt
        self._write_allowed, self._write_open_to_all = write_allowed_hashes, write_open_to_all
        self._locks: dict[str, asyncio.Lock] = {}

    def note_login(self, space_id: str, email: str | None, verified: bool) -> None:
        """Al iniciar sesión, la única vez que el email verificado está a la vista, se guarda su huella (o se borra)."""
        digest = email_hash(email, self._email_salt) if email and verified else None
        self.store.set_email_hash(space_id, digest, self._clock())

    def paste_permitted(self, space_id: str) -> bool:
        """Sin lista, todas las cuentas. Con lista, solo las que entraron con un email verificado que está en ella."""
        if not self._paste_allowed:
            return True
        return self.store.email_hash_of(space_id) in self._paste_allowed

    async def start(self, space_id: str) -> tuple[str, str]:
        """(URL de autorización, nonce para la cookie del navegador que inicia el flujo)."""
        verifier, challenge = pkce_pair()
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        url = await self.oauth.authorize_url(self.redirect_uri, state, challenge)
        self.store.put_pending(state, nonce, Pending(space_id, verifier, self.redirect_uri), self._clock(),
                               PASTE_PENDING_TTL if self.paste_mode else PENDING_TTL)
        return url, nonce

    def write_permitted(self, space_id: str) -> bool:
        """El permiso de ESCRITURA desde la web depende solo de la lista propia de escritura (`BELO_WRITE_ALLOWED_EMAILS`),
        igual en modo pegar y en modo redirect. Con `*`, vale toda cuenta cuyo último inicio de sesión dejó un email
        verificado (sin email verificado no hay huella: no). Con lista, solo los emails de ella. Sin lista, nadie
        (fail-closed). No mira la lista de lectura."""
        digest = self.store.email_hash_of(space_id)
        if digest is None:
            return False
        return self._write_open_to_all or digest in self._write_allowed

    async def start_write(self, space_id: str, scope: str) -> tuple[str, str]:
        """(URL de autorización, nonce para la cookie del navegador) del permiso de escritura. El `state` lleva un prefijo
        propio: un `state` de lectura nunca sirve aquí ni uno de escritura sirve en la lectura. Vive 5 minutos y es de un
        solo uso, como el de lectura. El nonce solo lo usa el modo redirect (en modo pegar la sesión liga el `state`)."""
        verifier, challenge = pkce_pair()
        state, nonce = WRITE_STATE_PREFIX + secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        url = await self.oauth.authorize_url(self.redirect_uri, state, challenge, scope=scope, purpose="write")
        self.store.put_pending(state, nonce, Pending(space_id, verifier, self.redirect_uri, scope), self._clock(),
                               WRITE_PENDING_TTL)
        return url, nonce

    async def complete_write(self, space_id: str, state: str, code: str) -> dict:
        """Modo pegar: canjea el code del flujo de escritura y devuelve los tokens SIN guardarlos aquí: quien los guarda (el
        vínculo de escritura, con su propia llave) valida los permisos. El `state` debe ser de escritura, de ESTE espacio,
        vigente y sin usar."""
        if not state.startswith(WRITE_STATE_PREFIX):
            raise StateInvalid("no es un state de escritura")
        pending = self.store.pop_pending_for_space(state, space_id, self._clock())
        if pending is None or not pending.scope:
            raise StateInvalid("state desconocido, vencido, usado o de otra sesión")
        return await self._exchange_write(pending, code)

    def take_write_pending(self, state: str, nonce: str) -> Pending:
        """Modo redirect: consume el `state` de escritura (un solo uso) si es de este navegador (la cookie con el nonce) y
        sigue vigente. El callback no trae la sesión (la cookie es SameSite=Strict): el espacio sale del `state` guardado."""
        if not state.startswith(WRITE_STATE_PREFIX):
            raise StateInvalid("no es un state de escritura")
        pending = self.store.pop_pending(state, nonce, self._clock())
        if pending is None or not pending.scope:
            raise StateInvalid("state desconocido, vencido, usado o de otro navegador")
        return pending

    async def complete_write_redirect(self, pending: Pending, code: str) -> dict:
        """Canjea el code de un `state` ya consumido con `take_write_pending` (el llamador comprueba antes que el espacio
        sigue permitido) y devuelve los tokens SIN guardarlos."""
        return await self._exchange_write(pending, code)

    async def _exchange_write(self, pending: Pending, code: str) -> dict:
        return await self.oauth.exchange_code(pending.redirect_uri, code, pending.verifier, scope=pending.scope or "",
                                              purpose="write")

    async def complete(self, state: str, nonce: str, code: str) -> str:
        """Canjea el code y guarda los tokens cifrados. Devuelve el espacio al que quedó ligado el `state`."""
        if state.startswith(WRITE_STATE_PREFIX):
            raise StateInvalid("un state de escritura no completa la lectura")
        pending = self.store.pop_pending(state, nonce, self._clock())
        if pending is None:
            raise StateInvalid("state desconocido, vencido o de otro navegador")
        return await self._finish(pending, code)

    async def complete_pasted(self, space_id: str, state: str, code: str) -> str:
        """Igual que `complete`, para la dirección pegada: el `state` debe ser de ESTE espacio, vigente y sin usar."""
        if state.startswith(WRITE_STATE_PREFIX):
            raise StateInvalid("un state de escritura no completa la lectura")
        pending = self.store.pop_pending_for_space(state, space_id, self._clock())
        if pending is None:
            raise StateInvalid("state desconocido, vencido, usado o de otra sesión")
        return await self._finish(pending, code)

    async def _finish(self, pending: Pending, code: str) -> str:
        tokens = await self.oauth.exchange_code(pending.redirect_uri, code, pending.verifier)
        self._require_read_scope(tokens)
        if not tokens.get("refresh_token"):
            log.warning("belo no devolvió refresh_token: el vínculo durará lo que dure el access_token")
        self.store.save_tokens(pending.space_id, tokens, self._clock())
        return pending.space_id

    async def same_account(self, space_id: str, write_token: str) -> bool:
        """¿La cuenta de belo del token de ESCRITURA es la misma del vínculo de lectura de este espacio? Fail-closed: si no se
        puede comprobar, no. belo no expone una identidad (no hay una herramienta de perfil), así que se compara una huella de
        lo que las dos fichas leen con `account:read` y `transactions:read`: los saldos por moneda y los últimos movimientos."""
        return await self.account_verdict(space_id, write_token) == "same"

    async def account_verdict(self, space_id: str, write_token: str) -> str:
        """`same` si las dos fichas son la misma cuenta; `empty` si la cuenta leída no tiene movimientos (no se puede
        comprobar, pero la causa tiene arreglo: hacer un primer movimiento); `mismatch` en cualquier otro caso."""
        calls = [(READ_TOOLS["balances"], {}), (READ_TOOLS["transactions"], {"limit": norm.MAX_TRANSACTIONS})]
        try:
            mine = await self._read(space_id, calls)
            theirs = await self.reader.call_tools(write_token, calls)
        except Exception:  # noqa: BLE001 — sin lectura, sin permiso o belo caído: no se puede comprobar
            return "mismatch"
        if _same_account(mine, theirs):
            return "same"
        return "empty" if _no_movements(mine) else "mismatch"

    def _require_read_scope(self, tokens: dict) -> None:
        """Con el cliente fijo, belo puede haberlo aprobado con más permisos que los de lectura: un token de LECTURA cuyo permiso
        concedido se sale de `SCOPE` no se guarda ni se usa."""
        fixed = self.oauth.fixed_client_id
        if fixed and tokens.get("client_id") == fixed and not set(str(tokens.get("scope") or "").split()) <= set(SCOPE.split()):
            raise BeloLinkError("el permiso concedido para leer excede el de lectura")

    def disconnect(self, space_id: str) -> None:
        self.store.delete_link(space_id)

    def is_connected(self, space_id: str) -> bool:
        return self.store.has_link(space_id)

    async def account(self, space_id: str) -> dict:
        """A qué cuenta de belo está vinculado el espacio: `{"belotag": str | None}`. El MCP no expone el correo ni un perfil;
        el belotag sale de la propia cuenta en la libreta (`tier: self`, dirección BELOTAG). Se lee una vez y se guarda junto al
        vínculo (se borra con él). Lo que no aparece queda en `None`: nunca se inventa. Lanza `ReauthRequired` si hay que
        reconectar; cualquier otro fallo de lectura devuelve `None` (la conexión sigue siendo la del registro local)."""
        known = self.store.belotag_of(space_id)
        if known is not None:
            return {"belotag": known}
        if not self.is_connected(space_id):
            return {"belotag": None}
        try:
            self._require(space_id, "contacts")
            (res,) = await self._read(space_id, [(READ_TOOLS["contacts"], {"addressType": "BELOTAG"})])
        except ReauthRequired:
            raise
        except Exception as exc:  # noqa: BLE001 — sin permiso o belo caído: se muestra la conexión sin la identidad
            log.info("belo_account_unread %s", type(exc).__name__)
            return {"belotag": None}
        tag = None if isinstance(res, ToolFailure) else norm.own_belotag(res)
        if tag is not None and self.is_connected(space_id):          # no se guarda si se desconectó mientras se leía
            self.store.save_belotag(space_id, tag, self._clock())
        return {"belotag": tag}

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
                    fresh = await self.oauth.refresh(client_id, tokens["refresh_token"], tokens.get("scope"))
                except ReauthRequired:
                    self.store.delete_link(space_id)
                    raise
                tokens = {**fresh, "client_id": client_id, "redirect_uri": redirect_uri}
                try:
                    self._require_read_scope(tokens)
                except BeloLinkError:
                    self.store.delete_link(space_id)
                    raise ReauthRequired("el permiso renovado excede el de lectura") from None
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

    # ------------------------------------------------------------------ lectura ampliada (solo lectura, por permiso)
    def granted_scopes(self, space_id: str) -> set[str] | None:
        """Permisos con que se obtuvo el vínculo; None si no se guardaron (entonces se intenta y se ve qué responde)."""
        tokens = self.store.tokens(space_id)
        text = str((tokens or {}).get("scope") or "").strip()
        return set(text.split()) if text else None

    def _require(self, space_id: str, tool: str) -> None:
        """Sin el permiso en el vínculo ni siquiera se llama: es la respuesta cierta y no gasta una sesión MCP."""
        needed = TOOL_SCOPES[tool]
        granted = self.granted_scopes(space_id)
        if granted is not None and needed not in granted:
            raise PermissionMissing(needed)

    @staticmethod
    def _result(res: Any, tool: str) -> Any:
        if isinstance(res, ToolFailure):
            if res.denied:
                raise PermissionMissing(TOOL_SCOPES[tool])
            raise BeloLinkError(f"{READ_TOOLS[tool]} falló")
        return res

    async def vault_yields(self, space_id: str) -> dict:
        """Cada alcancía con lo que ya ganó (hoy, mes y total). Lanza `PermissionMissing` o `BeloLinkError`."""
        self._require(space_id, "vault")
        (listing,) = await self._read(space_id, [(READ_TOOLS["vaults"], {})])
        if isinstance(listing, ToolFailure):
            raise BeloLinkError("belo_list_vaults falló")
        base, ids = norm.vaults(listing), norm.vault_ids(listing)
        picked = [(b, i) for b, i in zip(base, ids) if i][:norm.MAX_VAULT_DETAILS]
        details = await self._read(space_id, [(READ_TOOLS["vault"], {"vaultId": i}) for _, i in picked]) if picked else []
        out, partial = [], len(base) > len(picked)
        for (b, _), res in zip(picked, details):
            d = None if isinstance(res, ToolFailure) else norm.vault_detail(res)
            if isinstance(res, ToolFailure) and res.denied:
                raise PermissionMissing(TOOL_SCOPES["vault"])
            if d is None or d["earned"] is None:
                partial = True
                out.append({**b, "earned": None})
            else:
                out.append({"name": b["name"], "balance": d["balance"] or b["balance"],
                            "currency": d["currency"] or b["currency"], "rate": d["rate"] or b["rate"],
                            "earned": d["earned"]})
        return {"vaults": out, "partial": partial}

    async def contacts(self, space_id: str, search: str = "") -> list[dict]:
        """Libreta de contactos (hasta 30), con las cuentas enmascaradas."""
        self._require(space_id, "contacts")
        args = {"search": search} if search else {}
        (res,) = await self._read(space_id, [(READ_TOOLS["contacts"], args)])
        return norm.contacts(self._result(res, "contacts"))

    async def contact(self, space_id: str, contact_id: str) -> dict:
        """Un contacto con sus cuentas completas, para rellenar el formulario de una persona nueva."""
        self._require(space_id, "contact")
        (res,) = await self._read(space_id, [(READ_TOOLS["contact"], {"contactId": contact_id})])
        found = norm.contact(self._result(res, "contact"))
        if found is None:
            raise BeloLinkError("belo_get_contact devolvió una forma desconocida")
        return found

    async def deposit_addresses(self, space_id: str) -> list[dict]:
        """Direcciones de depósito en USDT y USDC, una por moneda y red."""
        self._require(space_id, "deposit_addresses")
        results = await self._read(space_id, [(READ_TOOLS["deposit_addresses"], {"currency": c}) for c in DEPOSIT_CURRENCIES])
        out: list[dict] = []
        failed = 0
        for currency, res in zip(DEPOSIT_CURRENCIES, results):
            if isinstance(res, ToolFailure):
                if res.denied:
                    raise PermissionMissing(TOOL_SCOPES["deposit_addresses"])
                failed += 1
                continue
            out += norm.deposit_addresses(res, currency)
        if failed == len(DEPOSIT_CURRENCIES):
            raise BeloLinkError("belo_get_deposit_addresses falló")
        return out

    async def transaction(self, space_id: str, transaction_id: str) -> dict:
        """Un movimiento y su estado actual (cada lectura trae el último)."""
        self._require(space_id, "transaction")
        (res,) = await self._read(space_id, [(READ_TOOLS["transaction"], {"transactionId": transaction_id})])
        found = norm.transaction_detail(self._result(res, "transaction"))
        if found is None:
            raise BeloLinkError("belo_get_transaction devolvió una forma desconocida")
        return found
