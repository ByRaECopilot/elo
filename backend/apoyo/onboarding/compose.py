"""Del borrador a las `MandateRules` y al avance «N/5» (contract.md §4-§5). Todo es puro: no lee ni escribe nada."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from apoyo.domain import MandateRules

from .model import CutPlan, MonthlyDayPlan, OnboardingDraft, PaymentRow

STEP_KEYS = ("belo", "income_goal", "contacts", "payments", "approval_threshold", "sign")
STEPS_TOTAL = len(STEP_KEYS)


@dataclass(frozen=True)
class OnboardingDefaults:
    """Lo que el guion no pregunta y el plan exige. Son decisiones del dueño: se cambian aquí y en ningún otro sitio."""

    support_cap_income_bps: int = 10_000          # D1: el apoyo puede usar todo lo cobrado
    buffer_share_of_goal_bps: int = 1_000         # D2: la reserva es el 10 % de la meta de ingresos...
    buffer_min_minor: int = 100                   # ...con un mínimo de USD 1
    savings_surplus_bps: int = 0                  # D3: no se aparta nada del sobrante que la persona no haya pedido
    savings_goal_name: str = "Mi meta"            # la etiqueta del `own_goal` que siembra `seed_owner_space`
    savings_asset: str = "USDT"
    priority_order: tuple[str, ...] = ("obligations", "team", "support", "buffer", "savings")
    approval_window_minutes: int = 15
    cut_time: str = "18:00"                       # la hora por defecto de todo corte; la persona puede elegir otra (`cut_time`)
    twice_monthly_day: int = 15                   # «dos veces al mes» = este día + fin de mes
    default_purpose: str = "apoyo"
    default_obligation_label: str = "Pago"


ONBOARDING_DEFAULTS = OnboardingDefaults()


def cut_rules(plan: CutPlan, defaults: OnboardingDefaults = ONBOARDING_DEFAULTS,
              cut_time: str | None = None) -> list[dict]:
    """La `cut_schedule.rules` que corresponde a la elección de la persona (`kind` de `MandateRules`).
    La misma hora para todas las reglas: la elegida (`cut_time`) o, sin ella, la de `defaults`."""
    t = cut_time or defaults.cut_time
    if isinstance(plan, MonthlyDayPlan):
        return [{"kind": "monthly_day", "day": plan.monthly_day, "time": t}]
    if plan == "month_end":
        return [{"kind": "month_end", "time": t}]
    return [{"kind": "monthly_day", "day": defaults.twice_monthly_day, "time": t}, {"kind": "month_end", "time": t}]


def compose_rules(draft: OnboardingDraft, label_of: Callable[[str], str | None],
                  defaults: OnboardingDefaults = ONBOARDING_DEFAULTS) -> MandateRules:
    """Las reglas que firmaría el borrador. Exige meta y tope puestos (`can_compose`).

    `per_move_cap` nunca queda igual al tope de confirmación cuando la meta es mayor: con los dos iguales todo envío
    sobre el tope se bloquearía y nunca se pediría el OK."""
    goal, threshold = draft.income_goal_minor, draft.approval_threshold_minor
    if goal is None or threshold is None:
        raise ValueError("el borrador no tiene meta o tope de confirmación")
    rows = {kind: [p for p in draft.payments if p.kind == kind] for kind in ("obligation", "support", "team")}
    return MandateRules.model_validate({
        "base_currency": "USD",
        "expected_monthly_income_minor": goal,
        "priority_order": list(defaults.priority_order),
        "obligations": [{"key": p.id,
                         "label": (p.label or label_of(p.destination_id) or defaults.default_obligation_label)[:80],
                         "destination_id": p.destination_id, "pay_amount_minor": p.amount_minor,
                         "pay_currency": p.currency, "due_day": p.due_day} for p in rows["obligation"]],
        "support": [{"beneficiary_id": p.beneficiary_id, "destination_id": p.destination_id,
                     "purpose": p.purpose or defaults.default_purpose, "pay_amount_minor": p.amount_minor,
                     "pay_currency": p.currency} for p in rows["support"]],
        "team": [{"beneficiary_id": p.beneficiary_id, "destination_id": p.destination_id, "project": p.project,
                  "pay_amount_minor": p.amount_minor, "pay_currency": p.currency} for p in rows["team"]],
        "support_cap_income_bps": defaults.support_cap_income_bps,
        "buffer_target_minor": max(defaults.buffer_min_minor, goal * defaults.buffer_share_of_goal_bps // 10_000),
        "savings": {"goal_name": defaults.savings_goal_name, "goal_target_minor": goal,
                    "surplus_bps": defaults.savings_surplus_bps, "target_asset": defaults.savings_asset},
        "approval_threshold_minor": threshold,
        "per_move_cap_minor": max(threshold, goal),
        "cut_schedule": {"rules": cut_rules(draft.cut_plan, defaults, draft.cut_time)},
        "approval_window_minutes": defaults.approval_window_minutes,
    })


def can_compose(draft: OnboardingDraft) -> bool:
    return (draft.income_goal_minor is not None and draft.approval_threshold_minor is not None
            and bool(draft.payments))


# Qué tipo de fila puede originar cada código, para ligar un problema de la firma a la fila que lo causó.
_KINDS_OF_CODE: dict[str, tuple[str, ...]] = {
    "UNREGISTERED_DESTINATION": ("support", "obligation", "team"),
    "UNKNOWN_BENEFICIARY": ("support", "team"),
    "SUPPORT_BENEFICIARY_IS_TEAM": ("support",),
    "TEAM_BENEFICIARY_NOT_COLLABORATOR": ("team",),
    "DESTINATION_BENEFICIARY_MISMATCH": ("support", "team"),
    "OBLIGATION_DESTINATION_KIND": ("obligation",),
}


def row_issues(details: list[dict], draft: OnboardingDraft) -> list[dict]:
    """`details` de `mandate_issues` → `[{"row_id", "path", "code"}]`. Un problema que toca varias filas sale una vez
    por fila; uno sin fila identificable (p. ej. clave repetida) sale con `row_id: null`."""
    out: list[dict] = []
    for d in details:
        path, code = d["path"], d["code"]
        kind_ref, _, ref = path.partition(":")
        rows: list[PaymentRow] = []
        if ref:
            field = "destination_id" if kind_ref == "destination_id" else "beneficiary_id"
            rows = [p for p in draft.payments if getattr(p, field) == ref and p.kind in _KINDS_OF_CODE.get(code, ())]
        elif path == "team":
            seen: dict[tuple[str, str], list[PaymentRow]] = {}
            for p in draft.payments:
                if p.kind == "team":
                    seen.setdefault((p.beneficiary_id or "", (p.project or "").casefold()), []).append(p)
            rows = [p for group in seen.values() if len(group) > 1 for p in group]
        out.extend({"row_id": p.id, "path": path, "code": code} for p in rows)
        if not rows:
            out.append({"row_id": None, "path": path, "code": code})
    return out


def progress(*, draft: OnboardingDraft, intro_seen: bool, signed: bool, has_contacts: bool,
             issues: list[dict], belo_ok: bool) -> dict:
    """Vista del avance. `done` por paso, `next_step` (el primero sin hacer) y los conteos; todo derivado, nada guardado.

    `belo_ok`: belo ya está conectado o no aplica a esta cuenta; omitirlo en el asistente también lo da por hecho.
    Un plan firmado (cuenta existente, demo) deja todos los pasos hechos: no hay nada que migrar."""
    bad_rows = {i["row_id"] for i in issues if i["row_id"]}
    done = {
        "belo": belo_ok or draft.belo_skipped,
        "income_goal": draft.income_goal_minor is not None,
        "contacts": has_contacts,
        "payments": any(p.id not in bad_rows for p in draft.payments),
        "approval_threshold": draft.approval_threshold_minor is not None,
        "sign": signed,
    }
    if signed:
        done = dict.fromkeys(STEP_KEYS, True)
    next_step = None
    if not signed:
        next_step = "intro" if not intro_seen else next(k for k in STEP_KEYS if not done[k])
    return {"completed": signed, "intro_seen": intro_seen or signed, "steps_done": sum(done.values()),
            "steps_total": STEPS_TOTAL, "next_step": next_step,
            "steps": [{"key": k, "done": done[k]} for k in STEP_KEYS]}
