"""Palabra secreta del destinatario (F-13): implementa el puerto `Verifier` de `apoyo.domain.ports`."""

from .errors import (
    DestinationAlreadyVerified,
    DestinationExists,
    DestinationInvalid,
    DestinationNotFound,
    SecretNotAllowed,
    VerificationError,
)
from .secret import SecretHash, hash_secret, normalize_secret, verify_secret
from .service import FAMILY_KINDS, Registered, VerificationService, normalize_address

__all__ = [
    "DestinationAlreadyVerified", "DestinationExists", "DestinationInvalid", "DestinationNotFound",
    "FAMILY_KINDS", "Registered", "SecretHash", "SecretNotAllowed", "VerificationError", "VerificationService",
    "hash_secret", "normalize_address", "normalize_secret", "verify_secret",
]
