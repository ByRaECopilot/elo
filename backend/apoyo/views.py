"""Lecturas que el bot pide a otros módulos (`apoyo.telegram.views.SpaceViews`). Vive en la raíz de composición porque
junta al presentador de la API, el registro y la persona: el bot no los importa.

Los cortes (`cut_notice`, `period_text`) se leen del registro con las plantillas `cut.*` del motor de cortes."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apoyo.api.presenter import Presenter, mask_address
from apoyo.demo import persona_info
from apoyo.domain import Money, business_month, is_team_role
from apoyo.explain import period_text, rules_plain
from apoyo.telegram.views import (
    ApprovalNotice,
    CutNotice,
    VerificationOutcome,
    VerificationPrompt,
)

if TYPE_CHECKING:
    from apoyo.api.deps import Container


class AppViews:
    def __init__(self) -> None:
        self._c: Container | None = None

    def bind(self, container: Container) -> None:
        """El contenedor se arma después que el bot (que necesita estas vistas): se enlaza al terminar."""
        self._c = container

    @property
    def c(self) -> Container:
        if self._c is None:
            raise RuntimeError("AppViews sin enlazar")
        return self._c

    # ------------------------------------------------------------------ dueña
    def owner_name(self, space_id: str) -> str:
        space = self.c.ledger.space(space_id)
        return persona_info(space["persona_key"], space["owner_name"])["display_name"].split()[0]

    def plan_lines(self, space_id: str) -> list[str] | None:
        got = Presenter(self.c).mandate_rules(space_id)
        if got is None:
            return None
        names = {b["id"]: b["display_name"] for b in self.c.ledger.beneficiaries(space_id)}
        return rules_plain(got[1], names, self.c.ledger.space(space_id)["timezone"])

    async def month_text(self, space_id: str) -> str | None:
        month = business_month(self.c.clock(), self.c.ledger.space(space_id)["timezone"])
        return (await Presenter(self.c).summary(space_id, month))["text"]

    async def period_text(self, space_id: str) -> str | None:
        p = Presenter(self.c)
        got = p.next_cut_json(space_id)
        rows = self.c.ledger.unplanned_incomes(space_id)
        total = sum(r["amount_minor"] for r in rows)
        return period_text(next_local=got["scheduled_local"] if got else None, collected=Money(total, "USD").display,
                           collections=len(rows))

    async def cut_notice(self, space_id: str, cut_run_id: str) -> CutNotice | None:
        """El corte (plantilla `cut.*`), una línea por movimiento y las aprobaciones que quedaron abiertas."""
        row = self.c.ledger.cut_run(cut_run_id)
        if row is None or row["space_id"] != space_id:
            return None
        cut = await Presenter(self.c).cut_json(row)
        lines = [i["explanation"]["text"] for i in cut["intents"]]
        open_approvals = [ApprovalNotice(i["approval"]["id"], "open", i["explanation"]["text"])
                          for i in cut["intents"]
                          if i["status"] == "pending_approval" and i["approval"] and i["approval"]["decision"] is None]
        return CutNotice(text=cut["explanation"], lines=lines, approvals=open_approvals)

    # ------------------------------------------------------------------ aprobaciones
    async def approval_notice(self, space_id: str, approval_id: str) -> ApprovalNotice | None:
        L = self.c.ledger
        req = L.approval_request(approval_id)
        intent = L.intent(req["intent_id"]) if req else None
        if intent is None or intent["space_id"] != space_id:
            return None
        data = (await Presenter(self.c).intents_json([intent["id"]], space_id))[0]
        decision = (data["approval"] or {}).get("decision")
        state = {"approved": "approved", "rejected": "rejected", "expired": "expired"}.get(decision, "open")
        return ApprovalNotice(approval_id, state, data["explanation"]["text"])

    async def intent_text(self, space_id: str, intent_id: str) -> str:
        """La frase de una intención en su estado actual (la misma que ve la persona en Actividad)."""
        return (await Presenter(self.c).intents_json([intent_id], space_id))[0]["explanation"]["text"]

    # ------------------------------------------------------------------ verificación
    def _destination(self, space_id: str, destination_id: str):
        row = self.c.ledger.destination(destination_id)
        if row is None or row["space_id"] != space_id or row["beneficiary_id"] is None:
            return None, None
        return row, self.c.ledger.beneficiary(row["beneficiary_id"])

    def verification_prompt(self, space_id: str, destination_id: str) -> VerificationPrompt | None:
        dest, ben = self._destination(space_id, destination_id)
        if dest is None:
            return None
        return VerificationPrompt(
            beneficiary_id=ben["id"], beneficiary_name=ben["display_name"], owner_name=self.owner_name(space_id),
            label=dest["label"], masked_address=mask_address(dest["address_normalized"]),
            attempts_left=self._attempts_left(destination_id), team=is_team_role(ben["relationship"]))

    def verification_outcome(self, space_id: str, destination_id: str) -> VerificationOutcome | None:
        dest, ben = self._destination(space_id, destination_id)
        if dest is None:
            return None
        status = self.c.verification.status(destination_id, self.c.clock()).status
        if status not in ("verified", "held"):
            return None
        return VerificationOutcome(status, ben["display_name"], dest["label"], is_team_role(ben["relationship"]))

    def _attempts_left(self, destination_id: str) -> int:
        """Intentos que le quedan a la ronda vigente: lo dice el servicio de verificación."""
        v = self.c.verification.status(destination_id, self.c.clock())
        return max(0, v.max_failed_attempts - v.failed_attempts_24h)
