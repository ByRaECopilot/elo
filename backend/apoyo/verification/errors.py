"""Errores del servicio de verificación. La API los traduce a su código HTTP (api-contract §4.3)."""

from __future__ import annotations

# `details.path` de cada `details.code` de DESTINATION_INVALID
DETAIL_PATHS = {
    "SECRET_REQUIRED": "secret_word", "SECRET_NOT_ALLOWED": "secret_word", "SECRET_TOO_WEAK": "secret_word",
    "SHARED_BY_CALL_REQUIRED": "secret_shared_by_call", "KIND_NOT_ALLOWED": "kind",
    "INVALID_REPLACEMENT": "replaces_destination_id", "UNKNOWN_BENEFICIARY": "beneficiary_id",
}


class VerificationError(Exception):
    pass


class DestinationInvalid(VerificationError):
    """422 DESTINATION_INVALID: uno o más `details.code`."""

    def __init__(self, codes: list[str]) -> None:
        super().__init__(",".join(codes))
        self.codes = codes

    @property
    def details(self) -> list[dict]:
        return [{"path": DETAIL_PATHS.get(c, ""), "code": c} for c in self.codes]


class SecretNotAllowed(DestinationInvalid):
    """Una cuenta propia (`not_required`) no lleva palabra."""

    def __init__(self) -> None:
        super().__init__(["SECRET_NOT_ALLOWED"])


class DestinationExists(VerificationError):
    """409 DESTINATION_EXISTS."""


class DestinationAlreadyVerified(VerificationError):
    """409 DESTINATION_ALREADY_VERIFIED."""


class DestinationNotFound(VerificationError):
    """404: no existe, es de otro espacio o ya la reemplazó otra cuenta."""
