"""Verificación de ID tokens de Firebase Auth SIN cuenta de servicio.

Un ID token es un JWT RS256 firmado con las llaves públicas que Google publica (certificados X.509 por `kid`).
Se valida: firma, `exp`/`iat`, `aud` = projectId, `iss` = https://securetoken.google.com/<projectId>, `sub` no vacío y
`auth_time` no futuro (guía oficial de Firebase para verificar tokens con una librería JWT de terceros).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable

import httpx
import jwt
from cryptography.x509 import load_pem_x509_certificate

from . import AuthUnavailable, Identity, InvalidToken

log = logging.getLogger("apoyo.auth")

CERTS_URL = "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com"
_MAX_AGE = re.compile(r"max-age=(\d+)")
_DEFAULT_TTL = 3600
_MAX_TOKEN_CHARS = 4096
_LEEWAY_S = 10
MIN_REFETCH_S = 60.0       # mínimo entre dos descargas de certificados, haya salido bien o mal

# (certificados por kid, segundos de vigencia): lo devuelve el transporte; las pruebas inyectan uno sin red
CertFetcher = Callable[[], Awaitable[tuple[dict[str, str], int]]]


async def fetch_google_certs() -> tuple[dict[str, str], int]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(CERTS_URL)
        r.raise_for_status()
        m = _MAX_AGE.search(r.headers.get("cache-control", ""))
        return r.json(), int(m.group(1)) if m else _DEFAULT_TTL


class FirebaseVerifier:
    def __init__(self, project_id: str, fetch: CertFetcher = fetch_google_certs,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.project_id = project_id
        self._fetch, self._mono = fetch, monotonic
        self._keys: dict[str, object] = {}
        self._expires = 0.0
        self._last_fetch: float | None = None
        self._lock = asyncio.Lock()

    def _needs_certs(self, kid: str) -> bool:
        return self._mono() >= self._expires or kid not in self._keys

    async def _refresh(self, kid: str) -> None:
        """Descarga los certificados si hacen falta y no se descargaron hace menos de `MIN_REFETCH_S`: un `kid`
        inventado no obliga a ir a Google en cada intento. Si hay que esperar y la caché está vacía, no hay con qué
        verificar y se responde «indisponible»."""
        async with self._lock:
            if not self._needs_certs(kid):
                return
            now = self._mono()
            if self._last_fetch is not None and now - self._last_fetch < MIN_REFETCH_S:
                if not self._keys:
                    raise AuthUnavailable("certificados de Google inalcanzables")
                return
            self._last_fetch = now
            try:
                certs, ttl = await self._fetch()
            except Exception as exc:
                log.warning("firebase_certs_unavailable error=%s", type(exc).__name__)
                raise AuthUnavailable("certificados de Google inalcanzables") from exc
            self._keys = {k: load_pem_x509_certificate(pem.encode()).public_key() for k, pem in certs.items()}
            self._expires = self._mono() + ttl

    async def _public_key(self, kid: str):
        if self._needs_certs(kid):
            await self._refresh(kid)
        key = self._keys.get(kid)
        if key is None:
            raise InvalidToken("kid desconocido")
        return key

    async def verify(self, id_token: str) -> Identity:
        if not isinstance(id_token, str) or not id_token or len(id_token) > _MAX_TOKEN_CHARS:
            raise InvalidToken("token ausente o fuera de tamaño")
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise InvalidToken("cabecera ilegible") from exc
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise InvalidToken("alg/kid inválidos")
        key = await self._public_key(header["kid"])
        try:
            claims = jwt.decode(
                id_token, key, algorithms=["RS256"], audience=self.project_id,
                issuer=f"https://securetoken.google.com/{self.project_id}", leeway=_LEEWAY_S,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]})
        except jwt.PyJWTError as exc:
            raise InvalidToken(type(exc).__name__) from exc
        uid = claims.get("sub")
        if not isinstance(uid, str) or not uid or len(uid) > 128:
            raise InvalidToken("sub inválido")
        auth_time = claims.get("auth_time")
        if isinstance(auth_time, (int, float)) and auth_time > time.time() + _LEEWAY_S:
            raise InvalidToken("auth_time futuro")
        firebase = claims.get("firebase") if isinstance(claims.get("firebase"), dict) else {}
        email, name = claims.get("email"), claims.get("name")
        return Identity(uid=uid, email=email if isinstance(email, str) else None,
                        name=name if isinstance(name, str) else None,
                        sign_in_provider=firebase.get("sign_in_provider"),
                        email_verified=claims.get("email_verified") is True)
