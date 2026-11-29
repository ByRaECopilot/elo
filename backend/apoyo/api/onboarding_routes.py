"""Onboarding de Elo (F-32, contract.md §3): `GET`/`PUT /api/v1/onboarding`.

Solo lee el registro local y escribe en `onboarding.sqlite`: no llama a belo ni a ningún servicio externo y no mueve
dinero. Firmar sigue siendo `POST /api/v1/mandate`, con las reglas que devuelve `rules_preview` tal cual."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request

from apoyo.ledger.destinations import DestinationRepo
from apoyo.onboarding.compose import can_compose, compose_rules, progress, row_issues
from apoyo.onboarding.model import OnboardingBody, OnboardingDraft
from apoyo.onboarding.store import RevisionConflict

from .deps import ApiError, Container, SessionCtx, container_of, require_session, require_session_csrf
from .mandate_checks import mandate_issues

router = APIRouter(prefix="/api/v1")

# Con meta o tope sin poner no hay plan que mostrar, pero las filas ya pueden tener referencias rotas: se revisan con
# estos valores de relleno, que nunca salen en la respuesta.
_PLACEHOLDER_MINOR = 100


def onboarding_view(c: Container, space_id: str) -> dict:
    """`OnboardingView` del contrato. Sin servicio cableado no hay avance que calcular: lo pide quien llama."""
    assert c.onboarding is not None
    L = c.ledger
    stored = c.onboarding.get(space_id)
    draft = stored.draft if stored else OnboardingDraft()
    signed = L.latest_mandate(space_id)

    def label_of(did: str) -> str | None:
        d = L.destination(did)
        return d["label"] if d is not None and d["space_id"] == space_id else None

    preview, issues = None, []
    if draft.payments:
        probe = draft.model_copy(update={
            "income_goal_minor": draft.income_goal_minor or _PLACEHOLDER_MINOR,
            "approval_threshold_minor": draft.approval_threshold_minor or _PLACEHOLDER_MINOR})
        issues = row_issues(mandate_issues(L, space_id, compose_rules(probe, label_of)), draft)
        if can_compose(draft):
            preview = json.loads(compose_rules(draft, label_of).canonical_json())
    has_contacts = bool(L.beneficiaries(space_id)) or any(
        d["kind"] == "biller" for d in DestinationRepo(L).current_destinations(space_id))
    belo_connected = c.belo_link is not None and c.belo_link.is_connected(space_id)
    out = progress(draft=draft, intro_seen=bool(stored and stored.intro_seen_at), signed=signed is not None,
                   has_contacts=has_contacts, issues=issues, belo_ok=belo_connected or c.belo_link is None)
    # Qué mostrar del paso de belo, sin mentir: `done` solo cuenta el avance (omitir y «no aplica» no bloquean); esto dice POR QUÉ.
    belo_state = ("connected" if belo_connected else "unavailable" if c.belo_link is None
                  else "skipped" if draft.belo_skipped else "pending")
    return {"revision": stored.revision if stored else 0, "mandate_version": signed["version"] if signed else 0,
            **out, "belo_connected": belo_connected, "belo_state": belo_state, "draft": draft.model_dump(),
            "rules_preview": preview, "issues": issues,
            "can_sign": preview is not None and not issues}


def onboarding_summary(c: Container, space_id: str) -> dict | None:
    """El bloque `onboarding` de `/state`: lo justo para decidir si el panel muestra la tarjeta."""
    if c.onboarding is None:
        return None
    v = onboarding_view(c, space_id)
    return {k: v[k] for k in ("completed", "steps_done", "steps_total", "next_step")}


def _required(c: Container) -> None:
    if c.onboarding is None:
        raise ApiError(404, "NOT_FOUND", "No disponible.")


@router.get("/onboarding")
async def get_onboarding(request: Request, ctx: SessionCtx = Depends(require_session)) -> dict:
    c = container_of(request)
    _required(c)
    return onboarding_view(c, ctx.space_id)


@router.put("/onboarding")
async def put_onboarding(request: Request, body: OnboardingBody,
                         ctx: SessionCtx = Depends(require_session_csrf)) -> dict:
    """Guarda el borrador entero. Las referencias rotas no lo rechazan (se informan en `issues`) para poder retomar
    una fila a medias; la forma de cada campo sí se valida."""
    from . import _demo_rate_limit
    c = container_of(request)
    _required(c)
    _demo_rate_limit(c, ctx)
    ids = [p.id for p in body.payments]
    if len(ids) != len(set(ids)):
        raise ApiError(422, "VALIDATION_ERROR", "Hay datos inválidos en la solicitud.",
                       [{"path": "payments", "code": "DUPLICATE_ROW_ID"}])
    async with c.guardian.locks.get(ctx.space_id):      # el mismo candado que la firma: no se guarda a mitad de firmar
        if c.ledger.latest_mandate(ctx.space_id) is not None:
            raise ApiError(409, "ONBOARDING_COMPLETED", "Tu plan ya está firmado. Cámbialo desde Plan.")
        draft = OnboardingDraft(belo_skipped=body.belo_skipped, income_goal_minor=body.income_goal_minor,
                                approval_threshold_minor=body.approval_threshold_minor, payments=body.payments,
                                cut_plan=body.cut_plan, cut_time=body.cut_time)
        try:
            c.onboarding.put(ctx.space_id, body.base_revision, draft, body.intro_seen, c.clock())
        except RevisionConflict:
            raise ApiError(409, "ONBOARDING_REVISION_CONFLICT",
                           "Tu avance cambió en otra pestaña. Recarga para verlo.") from None
    return onboarding_view(c, ctx.space_id)
