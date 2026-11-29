"""Avisos del bot (api-contract §5.4). Implementa `Notifier`: nunca lanza hacia quien lo llama; sin chat vinculado no
se envía; un aviso que falla no se reintenta y no frena nada."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from apoyo.domain.expenses import is_doubtful
from apoyo.ledger import Ledger

from . import texts
from .outbox import Outbox
from .transport import TelegramTransport
from .views import SpaceViews

log = logging.getLogger("apoyo.telegram")


class TelegramNotifier:
    def __init__(self, ledger: Ledger, transport: TelegramTransport, views: SpaceViews,
                 clock: Callable[[], datetime], outbox: Outbox | None = None) -> None:
        self._repo = ledger.telegram
        self._expenses = ledger.expenses
        self._views = views
        self._out = outbox or Outbox(ledger, transport, clock)

    async def _safe(self, name: str, work: Callable[[], Awaitable[None]]) -> None:
        try:
            await work()
        except Exception as exc:
            log.warning("telegram_notify_failed event=%s type=%s", name, type(exc).__name__)

    # ------------------------------------------------------------------ al owner
    async def cut_recorded(self, space_id: str, cut_run_id: str) -> None:
        async def work() -> None:
            owner = self._repo.owner_link(space_id)
            notice = await self._views.cut_notice(space_id, cut_run_id) if owner else None
            if owner is None or notice is None:
                return
            body = "\n".join([notice.text, *[f"• {line}" for line in notice.lines]])
            await self._out.send(space_id, owner, "cut_report", cut_run_id, body)
            for ap in notice.approvals:
                await self._out.send(space_id, owner, "approval_request", ap.approval_id, ap.text,
                                     [(texts.APPROVE_LABEL, f"ap:{ap.approval_id}:a"),
                                      (texts.REJECT_LABEL, f"ap:{ap.approval_id}:r")])

        await self._safe("cut_recorded", work)

    async def approval_closed(self, space_id: str, approval_id: str) -> None:
        async def work() -> None:
            await self._out.close_approval(space_id, await self._views.approval_notice(space_id, approval_id))

        await self._safe("approval_closed", work)

    async def verification_changed(self, space_id: str, destination_id: str) -> None:
        """A la dueña: confirmada o retenida. El familiar ya recibe su respuesta en el mismo chat donde escribió."""
        async def work() -> None:
            owner = self._repo.owner_link(space_id)
            outcome = self._views.verification_outcome(space_id, destination_id) if owner else None
            if owner is None or outcome is None:
                return
            if outcome.status == "verified":
                what = "tus pagos del proyecto" if outcome.team else "tu apoyo"
                text = f"{outcome.beneficiary_name} confirmó la cuenta {outcome.label}. Ya puede recibir {what}."
            else:
                text = (f"Retuve la cuenta {outcome.label} de {outcome.beneficiary_name}: 3 intentos fallidos de la "
                        f"palabra secreta en 24 h. No le enviaré nada ahí. Llama a {outcome.beneficiary_name} y "
                        "define una palabra nueva en tu panel.")
            await self._out.send(space_id, owner, "verification_result", destination_id, text)

        await self._safe("verification_changed", work)

    # ------------------------------------------------------------------ al familiar
    async def verification_requested(self, space_id: str, destination_id: str) -> None:
        """Si el familiar ya tiene chat vinculado, el bot le pregunta solo."""
        async def work() -> None:
            prompt = self._views.verification_prompt(space_id, destination_id)
            link = self._repo.beneficiary_link(space_id, prompt.beneficiary_id) if prompt else None
            if prompt is None or link is None:
                return
            await self._out.send(space_id, link, "verification_prompt", destination_id,
                                 texts.verification_request(prompt.owner_name, prompt.beneficiary_name, prompt.label,
                                                            prompt.masked_address, prompt.team))

        await self._safe("verification_requested", work)

    # ------------------------------------------------------------------ pagos con belo
    async def expenses_recorded(self, space_id: str, movement_ids: list[str]) -> None:
        """Pagos nuevos de la cuenta, ya categorizados. No se pregunta por cada compra: lo seguro va en un solo aviso
        (con botón para cambiarlo si es una sola) y solo lo dudoso lleva la pregunta con las categorías."""
        async def work() -> None:
            owner = self._repo.owner_link(space_id)
            rows = [r for r in (self._expenses.get(i) for i in movement_ids) if r is not None] if owner else []
            if owner is None or not rows:
                return
            sure = [r for r in rows if not is_doubtful(r["category"], r["categorized_by"])]
            if len(sure) == 1:
                row = sure[0]
                await self._out.send(space_id, owner, "expense_notice", row["movement_id"], texts.expense_notice(row),
                                     [(texts.CHANGE_CATEGORY_LABEL, f"ec:{row['movement_id']}:menu")])
            elif sure:
                await self._out.send(space_id, owner, "expense_notice", None, texts.expense_batch(sure))
            for row in rows:
                if is_doubtful(row["category"], row["categorized_by"]):
                    await self._out.send(space_id, owner, "expense_question", row["movement_id"],
                                         texts.expense_question(row), texts.category_buttons(row["movement_id"]))

        await self._safe("expenses_recorded", work)

    # ------------------------------------------------------------------ faltante antes de un pago
    async def shortfall_warned(self, space_id: str, text: str) -> bool:
        """Aviso de faltante a la dueña. True si hay chat vinculado y se intentó (el envío no se reintenta); False sin
        chat: el aviso queda pendiente hasta que lo haya."""
        try:
            owner = self._repo.owner_link(space_id)
            if owner is None:
                return False
            await self._out.send_unrecorded(owner, "shortfall_notice", text)
            return True
        except Exception as exc:
            log.warning("telegram_notify_failed event=shortfall_warned type=%s", type(exc).__name__)
            return False

    # ------------------------------------------------------------------ reporte de la bolsa de Elo
    async def bag_reported(self, space_id: str, text: str) -> bool:
        """Reporte de la mañana de la bolsa a la dueña. True si hay chat vinculado y se intentó (el envío no se
        reintenta); False sin chat: el reporte espera a que lo haya, mientras siga siendo de esta noche."""
        try:
            owner = self._repo.owner_link(space_id)
            if owner is None:
                return False
            await self._out.send_unrecorded(owner, "bag_report", text)
            return True
        except Exception as exc:
            log.warning("telegram_notify_failed event=bag_reported type=%s", type(exc).__name__)
            return False
