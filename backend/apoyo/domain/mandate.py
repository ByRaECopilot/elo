"""MandateRules (api-contract §3.2) — validación estricta; campos desconocidos = error."""

from __future__ import annotations

import json
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

MAX_MINOR = 10_000_000_000        # el mismo tope que un cobro de la demo: 100 millones de unidades
Minor = Annotated[StrictInt, Field(gt=0, le=MAX_MINOR)]
Text = Annotated[str, Field(max_length=80)]
Id = Annotated[str, Field(max_length=80)]
MAX_RULES = 20
Bucket = Literal["obligations", "team", "support", "buffer", "savings"]
ShortfallMode = Literal["support_prorata", "support_by_priority", "support_hold"]
DEFAULT_SHORTFALL_MODE: ShortfallMode = "support_prorata"
BUCKETS: tuple[str, ...] = ("obligations", "team", "support", "buffer", "savings")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ObligationRule(_Strict):
    key: Text
    label: Text
    destination_id: Id
    pay_amount_minor: Minor
    pay_currency: Literal["PEN", "ARS", "USD"]
    due_day: Annotated[StrictInt, Field(ge=1, le=28)]


class SupportRule(_Strict):
    beneficiary_id: Id
    destination_id: Id
    purpose: Text
    pay_amount_minor: Minor
    pay_currency: Literal["ARS", "PEN", "USD"]


class TeamRule(_Strict):
    """Pago a un colaborador (rol «equipo») cuando entra el cobro de un proyecto: `project` es el texto que identifica
    al pagador del cobro (su contraparte o descripción). El pago es un intent de apoyo con propósito «proyecto»."""

    beneficiary_id: Id
    destination_id: Id
    project: Annotated[str, Field(min_length=1, max_length=80)]
    pay_amount_minor: Minor
    pay_currency: Literal["USD", "PEN", "ARS"]


class SavingsRule(_Strict):
    goal_name: Text
    goal_target_minor: Minor
    surplus_bps: Annotated[StrictInt, Field(ge=0, le=10000)]
    target_asset: Literal["USDT", "USDC"]


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
Time = Annotated[str, Field(pattern=HHMM)]


class WeeklyCut(_Strict):
    kind: Literal["weekly"]
    weekday: Annotated[StrictInt, Field(ge=1, le=7)]      # ISO: 1 = lunes
    time: Time


class MonthlyDayCut(_Strict):
    kind: Literal["monthly_day"]
    day: Annotated[StrictInt, Field(ge=1, le=28)]
    time: Time


class MonthEndCut(_Strict):
    kind: Literal["month_end"]
    time: Time


CutRule = Annotated[Union[WeeklyCut, MonthlyDayCut, MonthEndCut], Field(discriminator="kind")]


class CutSchedule(_Strict):
    """1..4 reglas; la zona es la del espacio. Dos reglas iguales las rechaza la firma (DUPLICATE_CUT_RULE)."""

    rules: Annotated[list[CutRule], Field(min_length=1, max_length=4)]

    def has_duplicates(self) -> bool:
        dumped = [r.model_dump_json() for r in self.rules]
        return len(dumped) != len(set(dumped))


class BagRule(_Strict):
    """«Bolsa para Elo»: lo que la persona deja que Elo mueva de noche entre sus alcancías, y con qué perfil. Es un monto
    en USD que ya está en sus alcancías (ahorro o libre): nunca sale de la reserva ni de los pagos, porque Elo solo mueve
    entre alcancías y no toca la cuenta principal. `start_vault` es la alcancía donde está hoy (por defecto, la de la meta)."""

    amount_minor: Minor
    profile: Literal["conservative", "moderate", "aggressive"]
    frequency: Literal["daily", "weekly"] = "daily"
    run_at: Time = "03:00"
    start_vault: Annotated[str, Field(min_length=1, max_length=80)] | None = None


class MandateRules(_Strict):
    base_currency: Literal["USD"] = "USD"
    expected_monthly_income_minor: Minor
    priority_order: list[Bucket]
    obligations: Annotated[list[ObligationRule], Field(max_length=MAX_RULES)]
    support: Annotated[list[SupportRule], Field(max_length=MAX_RULES)]
    team: Annotated[list[TeamRule], Field(max_length=MAX_RULES)] = []
    support_cap_income_bps: Annotated[StrictInt, Field(ge=0, le=10000)]
    buffer_target_minor: Minor
    savings: SavingsRule
    approval_threshold_minor: Minor
    per_move_cap_minor: Minor
    cut_schedule: CutSchedule
    approval_window_minutes: Annotated[StrictInt, Field(ge=5, le=1440)] = 15
    bag: BagRule | None = None
    shortfall_mode: ShortfallMode = DEFAULT_SHORTFALL_MODE   # cómo se reparte el apoyo cuando lo cobrado no alcanza

    @model_validator(mode="before")
    @classmethod
    def _legacy_order(cls, data):
        """Un plan firmado antes de «Tu equipo» trae 4 cubos: «team» entra justo antes de «support» (pagar el trabajo
        ya hecho va antes que el apoyo voluntario), sin cambiar nada del resto del orden."""
        order = data.get("priority_order") if isinstance(data, dict) else None
        if isinstance(order, list) and "team" not in order:
            at = order.index("support") if "support" in order else len(order)
            return {**data, "priority_order": [*order[:at], "team", *order[at:]]}
        return data

    @model_validator(mode="after")
    def _permutation(self) -> "MandateRules":
        if sorted(self.priority_order) != sorted(BUCKETS):
            raise ValueError("priority_order debe ser una permutación de obligations/team/support/buffer/savings")
        return self

    def canonical_json(self) -> str:
        data = self.model_dump()
        if data.get("bag") is None:          # un plan sin bolsa se firma byte a byte como antes de que existiera el campo
            data.pop("bag", None)
        if data.get("shortfall_mode") == DEFAULT_SHORTFALL_MODE:   # el modo por defecto no cambia la firma de un plan anterior
            data.pop("shortfall_mode", None)
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "MandateRules":
        return cls.model_validate_json(text)
