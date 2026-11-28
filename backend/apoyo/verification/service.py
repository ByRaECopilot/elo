"""Verificación del destino por palabra secreta (functional.md §7). Implementa el puerto `Verifier`.

No alcanza `executor`, `belo` ni `pipeline`: solo escribe el estado del destino; que un envío salga o no lo decide la
política al releerlo. Ni la palabra ni la respuesta del familiar se registran en logs ni en tablas.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from apoyo.domain import is_team_role
from apoyo.domain.ports import Notifier, VerifyResult
from apoyo.domain.verification import MAX_FAILED_ATTEMPTS, DestinationVerification
from apoyo.ledger import Ledger
from apoyo.ledger.destinations import DestinationRepo

from .errors import (
    DestinationAlreadyVerified,
    DestinationExists,
    DestinationInvalid,
    DestinationNotFound,
    SecretNotAllowed,
)
from .secret import SecretHash, hash_secret_async, secret_problems, verify_secret_async

log = logging.getLogger("apoyo.verification")

FAMILY_KINDS = ("phone", "belo_tag", "bank_account")
TEAM_KINDS = ("belo_tag",)       # un colaborador recibe en su belo: usuario de belo o dirección USDT
_CHAIN_ADDRESS = re.compile(r"^(0x[0-9a-fA-F]{40}|T[1-9A-HJ-NP-Za-km-z]{33})$")
_SPACES = re.compile(r"\s+")


def normalize_address(kind: str, address: str) -> str:
    """Forma canónica con la que se compara «la misma cuenta»."""
    text = address.strip()
    if kind == "phone":
        digits = re.sub(r"\D", "", text)
        return ("+" if text.startswith("+") else "") + digits
    if kind == "belo_tag":
        if _CHAIN_ADDRESS.match(text):      # una dirección USDT no es un usuario: en Tron las mayúsculas cuentan
            return text.casefold() if text.startswith("0x") else text
        return text.lstrip("@").casefold()
    if kind == "bank_account":
        return re.sub(r"[\s\-]", "", text).casefold()
    collapsed = _SPACES.sub(" ", text).casefold()
    return collapsed if collapsed.startswith("biller:") or not collapsed else f"biller:{collapsed}"


@dataclass(frozen=True)
class Registered:
    destination_id: str
    secret_id: str | None       # None para un pago propio: no hay ronda


class VerificationService:
    def __init__(self, ledger: Ledger, notifier: Notifier, clock: Callable[[], datetime]) -> None:
        self.ledger = ledger
        self.repo = DestinationRepo(ledger)
        self.notifier = notifier
        self._clock = clock

    # ---------------------------------------------------------------- consulta
    def status(self, destination_id: str, now: datetime) -> DestinationVerification:
        return self.repo.verification(destination_id, now)

    def pending_round_for(self, space_id: str, beneficiary_id: str) -> str | None:
        return self.repo.oldest_pending_round(space_id, beneficiary_id)

    # ---------------------------------------------------------------- registrar o cambiar una cuenta
    def _registration_problems(self, space_id: str, beneficiary_id: str | None, kind: str, address: str,
                               word: str | None, shared_by_call: bool,
                               replaces_id: str | None) -> list[str]:
        codes: list[str] = []
        if beneficiary_id is not None:
            ben = self.ledger.beneficiary(beneficiary_id)
            if ben is None or ben["space_id"] != space_id:
                codes.append("UNKNOWN_BENEFICIARY")
                ben = None
            if kind not in (TEAM_KINDS if ben is not None and is_team_role(ben["relationship"]) else FAMILY_KINDS):
                codes.append("KIND_NOT_ALLOWED")
            if word is None:
                codes.append("SECRET_REQUIRED")
            elif ben is not None:
                codes += secret_problems(word, ben["display_name"])
            if shared_by_call is not True:
                codes.append("SHARED_BY_CALL_REQUIRED")
        else:
            if kind != "biller":
                codes.append("KIND_NOT_ALLOWED")
            if word is not None:
                codes.append("SECRET_NOT_ALLOWED")
        if replaces_id is not None and not self._valid_replacement(space_id, beneficiary_id, replaces_id):
            codes.append("INVALID_REPLACEMENT")
        return codes

    def _valid_replacement(self, space_id: str, beneficiary_id: str | None, replaces_id: str) -> bool:
        old = self.repo.destination(replaces_id)
        return (old is not None and old["space_id"] == space_id and old["beneficiary_id"] == beneficiary_id
                and old["kind"] != "own_goal" and not self.repo.is_replaced(replaces_id))

    async def register_destination(self, space_id: str, session_id: str, *, beneficiary_id: str | None, kind: str,
                                   address: str, label: str, word: str | None, shared_by_call: bool,
                                   replaces_destination_id: str | None = None) -> Registered:
        """Crea el destino (nuevo o que reemplaza a otro) y, si es de un familiar, su primera ronda, en una sola
        transacción. Un pago propio (`biller`) no lleva palabra."""
        addr = normalize_address(kind, address)
        if not addr:
            raise ValueError("dirección vacía")

        def check() -> None:
            codes = self._registration_problems(space_id, beneficiary_id, kind, addr, word, shared_by_call,
                                                replaces_destination_id)
            if codes:
                raise DestinationInvalid(codes)
            if self.repo.current_with_address(space_id, kind, addr) is not None:
                raise DestinationExists("ya hay una cuenta vigente con esa dirección")

        check()
        h = await hash_secret_async(word) if word is not None else None
        with self.ledger.tx():
            check()
            now = self._clock()
            did = self.repo.insert_destination(space_id=space_id, beneficiary_id=beneficiary_id, kind=kind,
                                               address=addr, label=label, replaces_id=replaces_destination_id,
                                               session_id=session_id, now=now)
            secret_id = self._write_round(space_id, did, h, session_id, now) if h is not None else None
        if secret_id is not None:
            await self._notify(self.notifier.verification_requested, space_id, did)
        return Registered(did, secret_id)

    # ---------------------------------------------------------------- rondas
    def _write_round(self, space_id: str, destination_id: str, h: SecretHash, session_id: str, now: datetime) -> str:
        return self.repo.insert_round(space_id=space_id, destination_id=destination_id, kdf=h.kdf,
                                      kdf_params=h.kdf_params, salt_hex=h.salt_hex, hash_hex=h.hash_hex,
                                      session_id=session_id, now=now)

    def _round_target(self, space_id: str, destination_id: str):
        d = self.repo.destination(destination_id)
        if d is None or d["space_id"] != space_id or self.repo.is_replaced(destination_id):
            raise DestinationNotFound(destination_id)
        if not d["requires_verification"]:
            raise SecretNotAllowed()
        if self.repo.verification(destination_id, self._clock()).status == "verified":
            raise DestinationAlreadyVerified(destination_id)
        return d

    async def open_round(self, space_id: str, destination_id: str, word: str, session_id: str, *,
                         shared_by_call: bool = True) -> str:
        """Nueva ronda de una cuenta `pending_verification` o `held` (la única salida de una retención). Devuelve
        el `secret_id`."""
        d = self._round_target(space_id, destination_id)
        codes = []
        ben = self.ledger.beneficiary(d["beneficiary_id"])
        codes += secret_problems(word, ben["display_name"])
        if shared_by_call is not True:
            codes.append("SHARED_BY_CALL_REQUIRED")
        if codes:
            raise DestinationInvalid(codes)
        h = await hash_secret_async(word)
        with self.ledger.tx():
            self._round_target(space_id, destination_id)
            secret_id = self._write_round(space_id, destination_id, h, session_id, self._clock())
        await self._notify(self.notifier.verification_requested, space_id, destination_id)
        return secret_id

    # ---------------------------------------------------------------- intentos del familiar
    def _pending_secret(self, space_id: str, destination_id: str):
        """La ronda vigente si el destino está esperando la palabra; si no, None (se ignora el intento)."""
        d = self.repo.destination(destination_id)
        if d is None or d["space_id"] != space_id or not d["requires_verification"]:
            return None
        if self.repo.is_replaced(destination_id):
            return None
        if self.repo.verification(destination_id, self._clock()).status != "pending_verification":
            return None
        return self.repo.latest_secret(destination_id)

    async def attempt(self, space_id: str, destination_id: str, word: str, *,
                      channel: Literal["telegram", "demo"], telegram_link_id: str | None) -> VerifyResult:
        if (channel == "telegram") != (telegram_link_id is not None):
            raise ValueError("el canal telegram exige telegram_link_id y el demo no lo admite")
        secret = self._pending_secret(space_id, destination_id)
        if secret is None:
            return "ignored"
        stored = SecretHash(secret["kdf"], secret["kdf_params"], secret["salt_hex"], secret["hash_hex"])
        matched = await verify_secret_async(word, stored)
        result: VerifyResult
        with self.ledger.tx():
            again = self._pending_secret(space_id, destination_id)
            if again is None or again["id"] != secret["id"]:
                return "ignored"        # cambió mientras se calculaba el hash: otra ronda o ya no espera
            now = self._clock()
            self.repo.insert_attempt(space_id=space_id, destination_id=destination_id, secret_id=secret["id"],
                                     channel=channel, telegram_link_id=telegram_link_id, matched=matched, now=now)
            if matched:
                self.repo.insert_status(space_id, destination_id, "verified", "secret_matched", secret["id"], now)
                result = "verified"
            elif self.repo.failed_attempts(secret["id"], now) >= MAX_FAILED_ATTEMPTS:
                self.repo.insert_status(space_id, destination_id, "held", "too_many_attempts", secret["id"], now)
                result = "held"
            else:
                result = "mismatch"
        if result in ("verified", "held"):
            await self._notify(self.notifier.verification_changed, space_id, destination_id)
        return result

    # ---------------------------------------------------------------- avisos
    async def _notify(self, fn: Callable[[str, str], Awaitable[None]], space_id: str, destination_id: str) -> None:
        """Un aviso que falla no frena nada: solo queda el tipo del error (nunca el contenido)."""
        try:
            await fn(space_id, destination_id)
        except Exception as exc:
            log.warning("notify_failed type=%s", type(exc).__name__)
