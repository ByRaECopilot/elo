"""Órdenes por chat o voz: de la frase de la persona a un pago armado que espera su OK.

Une al intérprete (que lee el pedido y solo deja pasar lo que ella escribió), al registro (de dónde salen los únicos
destinos que se pueden usar) y al pipeline (que crea la intención y la pasa por el guardián). Ningún camino de aquí
ejecuta un pago: lo más lejos que llega es una solicitud de OK o una propuesta.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from apoyo.agent.orders import OrderReading, OrderTarget
from apoyo.domain import Money
from apoyo.domain.orders import OrderRequest, SwapRequest, parse_swap_order
from apoyo.domain.ports import OrderOutcome, TransferDesk
from apoyo.ledger import Ledger
from apoyo.ledger.destinations import DestinationRepo
from apoyo.pipeline import Pipeline

log = logging.getLogger("apoyo.orders")

Interpret = Callable[[str, tuple[OrderTarget, ...], str | None], Awaitable[OrderReading]]
Explain = Callable[[str, str], Awaitable[str]]        # (space_id, intent_id) -> la frase de la intención

NEW_ACCOUNT = "Para pagar a una cuenta nueva, primero regístrala con su palabra secreta."
REGISTER_HINT = "Lo haces en tu plan, en «Cuentas»."
UNAVAILABLE = "No pude leer tu orden ahora. Inténtalo de nuevo en un momento; no moví nada."
DUPLICATE = "Ya tienes ese pago esperando tu OK."
SWAP_OFF = "Todavía no cambio monedas por ti: hazlo en la app de belo."
NO_PLAN = "Primero firma tu plan: sin él no armo pagos."
NO_RATE = "No tengo una cotización confiable para esa moneda ahora. No moví nada; inténtalo en un momento."
CURRENCIES_ES = "dólares, soles o pesos argentinos"


def _join(names: list[str]) -> str:
    return ", ".join(names[:-1]) + " o " + names[-1] if len(names) > 1 else "".join(names)


class OrderService:
    def __init__(self, ledger: Ledger, pipeline: Pipeline, interpret: Interpret, explain: Explain,
                 transfers: TransferDesk | None = None) -> None:
        self._transfers = transfers
        self._ledger = ledger
        self._pipeline = pipeline
        self._interpret = interpret
        self._explain = explain

    def targets(self, space_id: str) -> tuple[OrderTarget, ...]:
        """Los únicos destinos que una orden puede usar: los vigentes que la persona registró. El de un familiar o
        colaborador solo es utilizable si ya confirmó su palabra secreta; un pago propio (`biller`) no la pide."""
        L, out = self._ledger, []
        for d in DestinationRepo(L).current_destinations(space_id):
            if d["kind"] == "own_goal":
                continue
            ben = L.beneficiary(d["beneficiary_id"]) if d["beneficiary_id"] else None
            names = (d["label"],) if ben is None else (ben["display_name"], ben["relationship"], d["label"])
            state = L.verification_state(d["id"])
            ready = state in ("not_required", "verified")
            out.append(OrderTarget(d["id"], d["label"], names, d["address_normalized"], ready,
                                   None if ready else state))
        return tuple(out)

    async def _phrase(self, space_id: str, intent_id: str) -> str:
        """La frase de la intención con la cotización de belo UNA vez. Si belo ya no deja leer (el vínculo de lectura se perdió),
        la orden queda armada igual y se dice sin inventar: describir una orden no puede tumbarla con un error."""
        try:
            phrase = await self._explain(space_id, intent_id)
        except Exception as exc:  # noqa: BLE001 — solo el tipo al log
            log.warning("order_explain_failed %s", type(exc).__name__)
            phrase = "Armé tu orden, pero no pude leer tu belo ahora para describirla. No moví nada."
        quote = self._transfers.quote_text(intent_id) if self._transfers is not None else ""
        return f"{phrase} {quote}".strip() if quote and quote not in phrase else phrase

    async def handle(self, space_id: str, text: str) -> OrderOutcome:
        swap = parse_swap_order(text)                       # «Pasa 1 USDT a soles»: se lee con código, sin modelo
        if swap is not None:
            return await self._handle_swap(space_id, swap)
        reading = await self._interpret(text, self.targets(space_id), space_id)
        asked = self._asked(reading)
        if asked is not None:
            return asked
        assert reading.target is not None and reading.amount_minor is not None and reading.currency is not None
        placement = await self._pipeline.place_order(
            space_id, OrderRequest(reading.target.destination_id, reading.amount_minor, reading.currency,
                                   reading.purpose))
        if placement.outcome == "duplicate":
            return OrderOutcome("asked", DUPLICATE, placement.intent_id, placement.approval_id)
        if placement.outcome == "no_mandate":
            return OrderOutcome("asked", NO_PLAN)
        if placement.outcome == "no_rate":
            return OrderOutcome("unavailable", NO_RATE)
        if placement.outcome == "refused":
            return OrderOutcome("blocked", placement.text or UNAVAILABLE)
        if placement.outcome == "quote_unavailable":
            return OrderOutcome("unavailable", placement.text or UNAVAILABLE)
        if placement.outcome == "invalid" or placement.intent_id is None:
            return OrderOutcome("unavailable", UNAVAILABLE)
        phrase = await self._phrase(space_id, placement.intent_id)
        if placement.outcome == "proposed" and placement.text:
            phrase = f"{phrase} {placement.text}"
        kind = {"needs_approval": "approval", "proposed": "proposed", "blocked": "blocked"}[placement.outcome]
        return OrderOutcome(kind, phrase, placement.intent_id, placement.approval_id)

    async def _handle_swap(self, space_id: str, swap: SwapRequest) -> OrderOutcome:
        if self._transfers is None or not self._transfers.can_swap(space_id):
            return OrderOutcome("asked", SWAP_OFF)
        placement = await self._pipeline.place_swap(space_id, swap)
        if placement.outcome == "swap_off":
            return OrderOutcome("asked", placement.text or SWAP_OFF)
        if placement.outcome == "refused":
            return OrderOutcome("blocked", placement.text or UNAVAILABLE)
        if placement.outcome == "quote_unavailable":
            return OrderOutcome("unavailable", placement.text or UNAVAILABLE)
        if placement.outcome == "duplicate":
            return OrderOutcome("asked", "Ya tienes ese cambio esperando tu OK.", placement.intent_id, placement.approval_id)
        if placement.outcome == "no_mandate":
            return OrderOutcome("asked", NO_PLAN)
        if placement.outcome == "invalid" or placement.intent_id is None:
            return OrderOutcome("unavailable", UNAVAILABLE)
        phrase = await self._phrase(space_id, placement.intent_id)
        if placement.outcome == "needs_approval":
            return OrderOutcome("approval", phrase, placement.intent_id, placement.approval_id)
        return OrderOutcome("blocked", phrase, placement.intent_id, placement.approval_id)

    def _asked(self, r: OrderReading) -> OrderOutcome | None:
        """La respuesta cuando la orden no se puede armar todavía; `None` si está lista."""
        extra = f" {r.note}" if r.note else ""
        label = r.target.label if r.target else ""
        name = r.target.names[0] if r.target else ""
        s = r.status
        if s == "ok":
            return None
        if s == "not_order":
            return OrderOutcome("not_order")
        if s == "unavailable":
            return OrderOutcome("unavailable", UNAVAILABLE)
        if s == "new_account":
            return OrderOutcome("new_account", f"{NEW_ACCOUNT} {REGISTER_HINT}{extra}")
        if s == "ambiguous":
            names = _join([f"«{o.label}»" for o in r.options])
            return OrderOutcome("asked", f"Tengo más de una cuenta que coincide: {names}. ¿A cuál? Repite la orden con ese nombre.{extra}")
        if s == "ask_destination":
            names = _join([f"«{o.label}»" for o in r.options])
            have = f" Puedo usar: {names}." if names else f" Todavía no tienes cuentas confirmadas. {REGISTER_HINT}"
            return OrderOutcome("asked", f"¿A quién se lo pago?{have}{extra}")
        if s == "not_ready":
            return OrderOutcome("asked", f"La cuenta «{label}» todavía no confirmó su palabra secreta: no envío nada ahí hasta que lo haga.{extra}")
        if s == "ask_amount":
            return OrderOutcome("asked", f"No encontré el monto en tu orden. ¿Cuánto le pago a «{label}»? Escríbelo completo, "
                                         f"por ejemplo: «Paga 50 dólares a {name}».{extra}")
        if s == "ask_currency":
            shown = Money(r.amount_minor or 0, "USD").display.split(" ")[-1]
            return OrderOutcome("asked", f"¿En qué moneda son {shown}: {CURRENCIES_ES}? Repite la orden diciéndolo.{extra}")
        return OrderOutcome("asked", f"Por ahora solo pago en {CURRENCIES_ES}.{extra}")


__all__ = ["OrderService", "NEW_ACCOUNT"]
