"""Estado de verificación de un destino (functional.md §7): lo que la política y la API leen."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from .timeutil import iso

VerificationStatus = Literal["not_required", "pending_verification", "verified", "held"]
MAX_FAILED_ATTEMPTS = 3
ATTEMPT_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class DestinationVerification:
    status: VerificationStatus
    status_since: datetime
    failed_attempts_24h: int = 0
    max_failed_attempts: int = MAX_FAILED_ATTEMPTS
    held_reason: Literal["too_many_attempts"] | None = None

    def to_json(self) -> dict:
        return {"status": self.status, "status_since": iso(self.status_since),
                "failed_attempts_24h": self.failed_attempts_24h, "max_failed_attempts": self.max_failed_attempts,
                "held_reason": self.held_reason}
