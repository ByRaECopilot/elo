"""Executor: ÚNICO módulo que invoca `BeloOperator`. Nunca es importado por `agent`/`llm`.

Tri-estado: `succeeded`/`failed` solo si el proveedor lo afirma. Timeout, error de transporte, respuesta ilegible
o cualquier excepción -> `unknown` (cuenta como gastado). Una excepción jamás se vuelve `failed`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from apoyo.belo import BeloOperator, DestinationRef, OperationReceipt, Payment
from apoyo.config import Settings
from apoyo.ledger import Ledger

log = logging.getLogger("apoyo.executor")
_TOKEN = {"ARS": "ARGt", "PEN": "PERt", "USD": "USDT"}


def build_rail(pay_currency: str, simulated: bool, fx_rate: str | None, fx_source: str | None,
               pair_code: str | None = None, fetched_at: datetime | None = None, asset: str | None = None,
               network: str = "arbitrum") -> dict:
    token = asset or _TOKEN.get(pay_currency, pay_currency)
    quote = None if fx_rate is None else {
        "rate": fx_rate, "source": fx_source, "pair_code": pair_code,
        "fetched_at": None if fetched_at is None else fetched_at.isoformat()}
    return {"token": token, "network": network, "simulated": simulated, "quote": quote}


class Executor:
    def __init__(self, ledger: Ledger, operator: BeloOperator, settings: Settings,
                 clock: Callable[[], datetime]) -> None:
        self.ledger = ledger
        self.operator = operator
        self.settings = settings
        self._clock = clock

    def provider_for(self, space_id: str) -> str:
        """`simulated` o `mcp` (dinero real de belo) para este espacio: un operador que enruta lo dice por espacio."""
        by_space = getattr(self.operator, "provider_for", None)
        return by_space(space_id) if by_space is not None else self.operator.provider

    async def run(self, start_id: str, intent_id: str) -> str:
        """Llama al proveedor y registra el resultado. Devuelve el `outcome` registrado."""
        L = self.ledger
        intent, start = L.intent(intent_id), L.start_for_intent(intent_id)
        dest = L.destination(intent["destination_id"])
        payment = Payment(
            debit_minor=intent["amount_minor"], debit_currency=intent["currency"],
            pay_minor=intent["pay_amount_minor"], pay_currency=intent["pay_currency"],
            rate=Decimal(intent["fx_rate"]) if intent["fx_rate"] else None,
            max_rate_deviation_bps=self.settings.fx_slippage_bps)
        ref_dest = DestinationRef(dest["kind"], dest["address_normalized"], dest["label"]) if dest else None
        reference = intent["purpose"] or intent["kind"]
        key = start["idempotency_key"]
        asset = intent["pay_currency"] if intent["kind"] == "savings_conversion" else None

        receipt: OperationReceipt | None = None
        error_code: str | None = None
        try:
            receipt = await asyncio.wait_for(self._call(intent["kind"], dest, intent["space_id"], ref_dest, payment,
                                                        reference, key, asset), self.settings.operator_timeout_s)
        except (asyncio.TimeoutError, TimeoutError):
            error_code = "TIMEOUT"
        except Exception as exc:  # cualquier excepción del proveedor es ambigua, no un fallo afirmado
            log.warning("operator_error type=%s", type(exc).__name__)
            error_code = "TRANSPORT_ERROR"

        if receipt is not None and receipt.outcome not in ("succeeded", "failed", "unknown"):
            receipt, error_code = None, "UNPARSEABLE"

        simulated = self.provider_for(intent["space_id"]) == "simulated"
        rail = build_rail(intent["pay_currency"], simulated, intent["fx_rate"], intent["fx_source"],
                          asset=asset if simulated else "USDT", network="arbitrum" if simulated else "belo")
        if receipt is None:
            outcome, ref, rec_minor, rec_cur, raw = "unknown", None, None, None, {"error": error_code}
        else:
            outcome, ref = receipt.outcome, receipt.provider_ref
            rec_minor, rec_cur, raw = receipt.received_minor, receipt.received_currency, receipt.raw
            error_code = receipt.error_code
        L.insert_result(start_id=start_id, outcome=outcome, provider_ref=ref, received_minor=rec_minor,
                        received_currency=rec_cur, error_code=error_code, rail=rail, raw=raw, now=self._clock())
        return outcome

    async def _call(self, kind, dest, space_id, ref_dest, payment, reference, key, asset):
        op = self.operator
        if kind == "savings_conversion":
            return await op.convert_to_goal(space_id, payment=payment, to_asset=asset, idempotency_key=key)
        if ref_dest is None:
            raise ValueError("destino ausente")  # la política lo bloquea antes; defensa en profundidad
        if kind == "own_payment" and dest["kind"] == "biller":
            return await op.pay_bill(space_id, destination=ref_dest, payment=payment, reference=reference,
                                     idempotency_key=key)
        return await op.send_transfer(space_id, destination=ref_dest, payment=payment, reference=reference,
                                      idempotency_key=key)
