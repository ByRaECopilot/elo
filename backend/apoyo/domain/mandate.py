"""MandateRules (api-contract §3.2) — validación estricta; campos desconocidos = error."""

from __future__ import annotations

import json
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

Minor = Annotated[StrictInt, Field(gt=0)]
Bucket = Literal["obligations", "support", "buffer", "savings"]
BUCKETS: tuple[str, ...] = ("obligations", "support", "buffer", "savings")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ObligationRule(_Strict):
    key: str
    label: str
    destination_id: str
    pay_amount_minor: Minor
    pay_currency: Literal["PEN", "ARS", "USD"]
    due_day: Annotated[StrictInt, Field(ge=1, le=28)]


class SupportRule(_Strict):
    beneficiary_id: str
    destination_id: str
    purpose: str
    pay_amount_minor: Minor
    pay_currency: Literal["ARS", "PEN", "USD"]


class SavingsRule(_Strict):
    goal_name: str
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


class MandateRules(_Strict):
    base_currency: Literal["USD"] = "USD"
    expected_monthly_income_minor: Minor
    priority_order: list[Bucket]
    obligations: list[ObligationRule]
    support: list[SupportRule]
    support_cap_income_bps: Annotated[StrictInt, Field(ge=0, le=10000)]
    buffer_target_minor: Minor
    savings: SavingsRule
    approval_threshold_minor: Minor
    per_move_cap_minor: Minor
    cut_schedule: CutSchedule
    approval_window_minutes: Annotated[StrictInt, Field(ge=5, le=1440)] = 15

    @model_validator(mode="after")
    def _permutation(self) -> "MandateRules":
        if sorted(self.priority_order) != sorted(BUCKETS):
            raise ValueError("priority_order debe ser una permutación de obligations/support/buffer/savings")
        return self

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "MandateRules":
        return cls.model_validate_json(text)
