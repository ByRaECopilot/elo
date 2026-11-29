"""Identidad de la persona (F-17): el backend nunca ve contraseñas; solo verifica el ID token que emite Firebase.

El puerto `IdentityVerifier` es lo único que conoce la API; `FirebaseVerifier` es su implementación de producción y
las pruebas inyectan un doble (sin red).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class InvalidToken(Exception):
    """El ID token no es válido (firma, emisor, audiencia, caducidad…). El motivo es para el log, no para el cliente."""


class AuthUnavailable(Exception):
    """No se pudo verificar por un fallo ajeno al token (certificados de Google inalcanzables)."""


@dataclass(frozen=True)
class Identity:
    uid: str
    email: str | None
    name: str | None
    sign_in_provider: str | None     # 'google.com', 'password', 'apple.com'…
    email_verified: bool = False     # solo `True` si el token lo dice con ese valor exacto


class IdentityVerifier(Protocol):
    async def verify(self, id_token: str) -> Identity: ...


from .firebase import FirebaseVerifier  # noqa: E402  (al final: firebase.py importa los tipos de arriba)

__all__ = ["AuthUnavailable", "FirebaseVerifier", "Identity", "IdentityVerifier", "InvalidToken"]
