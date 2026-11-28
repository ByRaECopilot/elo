"""Escritor falso completo: cuenta llamadas y puede fallar en un punto elegido. Sirve a los tests y a las pruebas locales;
nunca toca la red."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .port import InitiateResult, ProviderStatus, SecondFactor, StatusResult, VaultInfo, WriteNotSent

FailAt = Literal["before_send", "after_send"]


@dataclass
class FakeVaultWriter:
    """`second_factor`: `code_in_elo` (variante A) o `approve_in_belo` (variante B).

    - `fail_initiate_at`: `before_send` lanza `WriteNotSent` sin registrar la operación; `after_send` registra la
      operación y lanza `ConnectionError` (la llamada llegó, la respuesta no).
    - `initiate_outcome`: `accepted` | `rejected` | `unknown` (respuesta ilegible).
    - `status`: lo que responde `get_status` (lo cambian los tests).
    - `vault_balance_after_success`: si es False, la alcancía no sube aunque belo diga `success` (discrepancia).
    """

    second_factor: SecondFactor = "code_in_elo"
    vaults: list[VaultInfo] | None = field(default_factory=lambda: [VaultInfo("vault-1", "Viaje", "USDT", 0)])
    fail_initiate_at: FailAt | None = None
    fail_confirm_at: FailAt | None = None
    initiate_outcome: str = "accepted"
    status: ProviderStatus = "pending"
    valid_code: str = "482913"
    expires_at: datetime | None = None
    vault_balance_after_success: bool = True
    fail_list: bool = False
    exc_after_send: type[Exception] = ConnectionError

    initiate_calls: list[dict] = field(default_factory=list)
    confirm_calls: int = 0
    confirm_codes: list[str] = field(default_factory=list)       # solo para que un test compruebe que NO se persiste
    status_calls: int = 0
    list_calls: int = 0
    operations: dict[str, dict] = field(default_factory=dict)

    async def list_vaults(self) -> list[VaultInfo] | None:
        self.list_calls += 1
        if self.fail_list:
            raise ConnectionError("belo no responde")
        if self.vaults is None:
            return None
        return [VaultInfo(v.vault_ref, v.label, v.currency, self._balance(v)) for v in self.vaults]

    def _balance(self, v: VaultInfo) -> int | None:
        if v.balance_minor is None or not self.vault_balance_after_success or self.status != "success":
            return v.balance_minor
        credited = sum(op["amount_minor"] for op in self.operations.values() if op["vault_ref"] == v.vault_ref)
        return v.balance_minor + credited

    async def initiate_deposit(self, *, vault_ref: str, amount: Decimal, currency: str,
                               idempotency_key: str) -> InitiateResult:
        if self.fail_initiate_at == "before_send":
            raise WriteNotSent("WRITE_CONNECT_FAILED")
        self.initiate_calls.append({"vault_ref": vault_ref, "amount": amount, "currency": currency,
                                    "idempotency_key": idempotency_key})
        ref = f"op-{len(self.initiate_calls)}"
        self.operations[ref] = {"vault_ref": vault_ref, "amount_minor": int(amount * 100)}
        if self.fail_initiate_at == "after_send":
            raise self.exc_after_send("se cayó la conexión después de enviar")
        if self.initiate_outcome == "unknown":
            return InitiateResult("unknown", None, "unknown", "unknown", None, "UNPARSEABLE", {})
        if self.initiate_outcome == "rejected":
            return InitiateResult("rejected", ref, "unknown", "failed", None, "REJECTED", {"status": "rejected"})
        pending: ProviderStatus = "awaiting_code" if self.second_factor in ("code_in_elo", "approve_in_belo") else "pending"
        self.status = pending
        return InitiateResult("accepted", ref, self.second_factor, pending, self.expires_at, None, {"status": pending})

    async def confirm(self, *, operation_ref: str, code: str) -> StatusResult:
        self.confirm_calls += 1
        self.confirm_codes.append(code)
        if self.fail_confirm_at == "before_send":
            raise WriteNotSent("WRITE_CONNECT_FAILED")
        if self.fail_confirm_at == "after_send":
            raise ConnectionError("se cayó la conexión después de enviar")
        if code != self.valid_code:
            return StatusResult("awaiting_code", "INVALID_CODE", {"status": "awaiting_code"})
        self.status = "pending"
        return StatusResult("pending", None, {"status": "pending"})

    async def get_status(self, *, operation_ref: str) -> StatusResult:
        self.status_calls += 1
        return StatusResult(self.status, None, {"status": self.status})
