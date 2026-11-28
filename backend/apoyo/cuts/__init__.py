"""Calendario de cortes (functional.md §2.1) y pagos propios que tocan en cada corte (§3). Puro: sin E/S ni reloj.

Las horas son locales a la zona del espacio (`zoneinfo`). Una hora que no existe por un cambio de horario se corre
hacia adelante el hueco y una ambigua toma la primera ocurrencia (`fold=0`); Lima no cambia de horario.
"""

from __future__ import annotations

import calendar
import unicodedata
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from apoyo.domain import (
    CutRule,
    CutSchedule,
    MandateRules,
    MonthEndCut,
    MonthlyDayCut,
    ObligationRule,
    TeamRule,
    WeeklyCut,
)

_SCAN_DAYS = 40      # una regla mensual recurre en ≤ 31 días: 40 cubre cualquier mes y cualquier huso


def _instant(day: date, hhmm: str, zone: ZoneInfo) -> datetime:
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).astimezone(UTC)


def _is_last_day(day: date) -> bool:
    return day.day == calendar.monthrange(day.year, day.month)[1]


def _fires_on(rule: CutRule, day: date) -> bool:
    if isinstance(rule, WeeklyCut):
        return day.isoweekday() == rule.weekday
    if isinstance(rule, MonthlyDayCut):
        return day.day == rule.day
    if isinstance(rule, MonthEndCut):
        return _is_last_day(day)
    raise TypeError(f"regla de corte desconocida: {rule!r}")


def _instants_on(schedule: CutSchedule, zone: ZoneInfo, day: date) -> list[datetime]:
    return sorted({_instant(day, r.time, zone) for r in schedule.rules if _fires_on(r, day)})


def next_cut_at(schedule: CutSchedule, tz: str, after: datetime) -> datetime:
    """El menor instante del calendario estrictamente mayor que `after`."""
    zone = ZoneInfo(tz)
    start = after.astimezone(zone).date() - timedelta(days=1)
    for offset in range(_SCAN_DAYS + 2):
        for instant in _instants_on(schedule, zone, start + timedelta(days=offset)):
            if instant > after:
                return instant
    raise ValueError("el calendario no produce ningún corte")      # imposible con 1..4 reglas válidas


def latest_due_cut(schedule: CutSchedule, tz: str, since: datetime, now: datetime) -> datetime | None:
    """El mayor instante del calendario en `(since, now]`, o None."""
    zone = ZoneInfo(tz)
    today = now.astimezone(zone).date() + timedelta(days=1)
    for offset in range(_SCAN_DAYS + 2):
        due = [i for i in _instants_on(schedule, zone, today - timedelta(days=offset)) if i <= now]
        if due:
            best = due[-1]
            return best if best > since else None
    return None


def _month_after(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year + 1}-01" if mon == 12 else f"{year}-{mon + 1:02d}"


def obligations_due_at(rules: MandateRules, tz: str, cut_at: datetime, first_signed_month: str,
                       covered: frozenset[tuple[str, str]]) -> list[tuple[ObligationRule, str]]:
    """Pagos propios `(regla, mes)` que salen en el corte `cut_at`.

    Cada pago sale en el último corte del calendario en o antes de su vencimiento; si ninguno alcanzó, en el primer
    corte que corre después. Se consideran el mes del corte y el siguiente (nunca un mes anterior sin cubrir), sin
    ir antes de la primera firma y sin repetir lo que ya cubre una intención (`covered`).
    El siguiente corte se toma del calendario: un corte de demo no cuenta.
    """
    zone = ZoneInfo(tz)
    cut_day = cut_at.astimezone(zone).date()
    this_month = f"{cut_day.year}-{cut_day.month:02d}"
    next_calendar_day = next_cut_at(rules.cut_schedule, tz, cut_at).astimezone(zone).date()
    due: list[tuple[ObligationRule, str]] = []
    for month in (this_month, _month_after(this_month)):
        if month < first_signed_month:
            continue
        for rule in rules.obligations:
            if (rule.key, month) in covered:
                continue
            deadline = date(int(month[:4]), int(month[5:7]), rule.due_day)
            last_cut_before_deadline = cut_day <= deadline and next_calendar_day > deadline
            overdue = deadline < cut_day
            if last_cut_before_deadline or overdue:
                due.append((rule, month))
    return due


def _plain(text: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", (text or "").casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def team_due_at(rules: MandateRules, incomes: Iterable[tuple[str | None, str | None]]) -> list[TeamRule]:
    """Pagos al equipo que tocan en este corte: los de cada regla cuyo proyecto aparece en algún cobro del período.

    `incomes` son `(contraparte, descripción)` de los cobros que reparte el corte. El texto del proyecto se busca sin
    mayúsculas ni tildes en cualquiera de los dos. Cada regla sale una vez por corte, y como un cobro se reparte en un
    solo corte, un proyecto no se paga dos veces por el mismo cobro.
    """
    texts = [f"{_plain(counterparty)} | {_plain(description)}" for counterparty, description in incomes]
    return [rule for rule in rules.team if _plain(rule.project) and any(_plain(rule.project) in t for t in texts)]
