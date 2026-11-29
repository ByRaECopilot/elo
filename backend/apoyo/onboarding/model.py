"""Documento del borrador (contract.md §3.2): estricto, sin secretos ni números de cuenta."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from apoyo.domain.mandate import MAX_RULES, Id, Minor, Time

PaymentKind = Literal["support", "obligation", "team"]
Currency = Literal["PEN", "ARS", "USD"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PaymentRow(_Strict):
    """Una fila de pago. El tipo decide a qué regla del plan va: apoyo/remesa, pago fijo o colaborador."""

    id: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]
    kind: PaymentKind
    beneficiary_id: Id | None = None
    destination_id: Id
    amount_minor: Minor
    currency: Currency
    due_day: Annotated[StrictInt, Field(ge=1, le=28)] | None = None
    purpose: Annotated[str, Field(max_length=80)] | None = None
    project: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    label: Annotated[str, Field(max_length=80)] | None = None

    @model_validator(mode="after")
    def _by_kind(self) -> "PaymentRow":
        """Cada tipo lleva solo sus campos: lo que sobra o falta es un cuerpo mal formado, no una referencia rota."""
        is_obligation, is_team = self.kind == "obligation", self.kind == "team"
        if (self.beneficiary_id is None) != is_obligation:
            raise ValueError("beneficiary_id: obligatorio en apoyo y equipo, ausente en pago")
        if (self.due_day is not None) != is_obligation:
            raise ValueError("due_day: obligatorio solo en pago")
        if (self.project is not None) != is_team:
            raise ValueError("project: obligatorio solo en equipo")
        if self.purpose is not None and self.kind != "support":
            raise ValueError("purpose: solo en apoyo")
        if self.label is not None and not is_obligation:
            raise ValueError("label: solo en pago")
        return self


class MonthlyDayPlan(_Strict):
    """«Una vez al mes, el día N» (1..28, como `MonthlyDayCut`: todos los meses tienen esos días)."""

    monthly_day: Annotated[StrictInt, Field(ge=1, le=28)]


# Cuándo reparte: dos veces al mes (15 y fin de mes), solo fin de mes, o un día fijo. La hora va aparte (`cut_time`).
CutPlan = Union[Literal["twice_monthly", "month_end"], MonthlyDayPlan]


class OnboardingDraft(_Strict):
    belo_skipped: StrictBool = False       # «Omitir por ahora» en el paso de conectar belo
    income_goal_minor: Minor | None = None
    approval_threshold_minor: Minor | None = None
    payments: Annotated[list[PaymentRow], Field(max_length=MAX_RULES * 3)] = []
    cut_plan: CutPlan = "twice_monthly"    # borradores guardados sin el campo = el valor de siempre
    cut_time: Time | None = None           # «HH:MM» de todo corte; ausente/null = la hora por defecto (18:00)

    @model_validator(mode="after")
    def _per_kind(self) -> "OnboardingDraft":
        for kind in ("support", "obligation", "team"):
            if sum(1 for p in self.payments if p.kind == kind) > MAX_RULES:
                raise ValueError(f"payments: máximo {MAX_RULES} filas de tipo {kind}")
        return self


class OnboardingBody(OnboardingDraft):
    """Cuerpo de `PUT /onboarding`: el borrador entero más la revisión sobre la que se escribe."""

    base_revision: Annotated[StrictInt, Field(ge=0)]
    intro_seen: StrictBool = False
