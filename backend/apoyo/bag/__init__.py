"""La bolsa de Elo: el agente que trabaja mientras la persona duerme.

La persona asigna una BOLSA (monto en USD que ya está en sus alcancías), un PERFIL y una frecuencia; todo eso es una regla
más del plan (`MandateRules.bag`), firmada como el resto. Una vez al día, a la hora configurada en SU zona (03:00 por
defecto), `run_if_due` lee las alcancías, decide con `decide_bag` (lógica pura, `apoyo.domain.saving_advice`) dónde debe
estar la bolsa y lo anota en `bag.sqlite`:

- topes duros: solo dentro de la bolsa, a lo más un movimiento por noche (una fila por espacio y noche), nunca más que el
  monto de la bolsa ni que el saldo de origen; Elo mueve entre alcancías y no toca la cuenta principal, donde viven la
  reserva y los pagos;
- kill switch: respeta el global (archivo), la pausa del agente y la pausa propia de la bolsa;
- en la demo (dinero simulado) la noche se EJECUTA, simulada, y queda anotada; en una cuenta con belo real NO se ejecuta
  nada (no existe un permiso de belo para mover a una alcancía): queda una propuesta «esperando tu código en belo».

El reporte de la mañana sale por Telegram una sola vez por noche y solo si hubo movimiento o propuesta nueva.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from apoyo.config import Settings
from apoyo.domain import (
    CapabilitySet,
    can_analyze_bag,
    can_execute_bag,
    PROFILE_POLICIES,
    PROFILES,
    BagDecision,
    BagRule,
    MandateRules,
    Money,
    Vault,
    decide_bag,
    find_vault,
    iso,
    parse_iso,
)
from apoyo.domain.ports import Notifier
from apoyo.domain.saving_advice import DOLLAR_CURRENCIES
from apoyo.ledger import Ledger, new_id

from . import texts
from .store import BagStore, RunRecord

log = logging.getLogger("apoyo.bag")

REPORT_MAX_AGE = timedelta(hours=36)      # un aviso que no pudo salir en este lapso ya no es «de esta noche»: se descarta
WEEKLY_ISO_DAY = 1                        # frecuencia semanal: los lunes
VaultSource = Callable[[str], Awaitable[list[Vault] | None]]
# (moneda, "buy" = entrar a esa moneda | "sell" = salir de ella) -> costo % de cambiar DENTRO de belo (su bid/ask públicos
# frente al mid), o None si no se pudo leer. La bolsa se mueve entre alcancías de belo: ese es el costo que la afecta.
FxCostSource = Callable[[str, str], Awaitable[Decimal | None]]


class NoMandate(Exception):
    """No hay plan firmado: la bolsa es una regla del plan."""


class BagBlocked(Exception):
    """Elo está detenido: `reason` es `kill_switch`, `agent_paused` o `bag_paused`."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _usd(minor: int) -> dict:
    return Money(minor, "USD").to_dict()


class BagService:
    def __init__(self, ledger: Ledger, store: BagStore, settings: Settings, clock: Callable[[], datetime],
                 notifier: Notifier, vaults: VaultSource, linked: Callable[[str], bool],
                 capabilities: Callable[[str], CapabilitySet], fx_cost: FxCostSource | None = None) -> None:
        self._ledger, self.store, self._settings, self._clock = ledger, store, settings, clock
        self._notifier, self._vaults, self._linked, self._capabilities = notifier, vaults, linked, capabilities
        self._fx_cost = fx_cost
        self._locks: dict[str, asyncio.Lock] = {}

    # ------------------------------------------------------------------ insumos
    def _space(self, space_id: str):
        return self._ledger.space(space_id)

    def _tz(self, space_id: str) -> ZoneInfo:
        return ZoneInfo(self._space(space_id)["timezone"])

    def _local_now(self, space_id: str) -> datetime:
        return self._clock().astimezone(self._tz(space_id))

    def simulated(self, space_id: str) -> bool:
        """¿Esta noche se ejecuta (simulada)? Solo si la billetera declara que puede mover entre alcancías y el espacio es
        de demo; una cuenta con belo real o una cuenta propia nunca ejecuta: queda en propuesta."""
        row = self._space(space_id)
        return (row is not None and row["kind"] == "demo" and not self._linked(space_id)
                and can_execute_bag(self._capabilities(space_id)))

    def mode(self, space_id: str) -> str:
        if self.simulated(space_id):
            return "simulated"
        return "proposal" if self._linked(space_id) and can_analyze_bag(self._capabilities(space_id)) else "unlinked"

    def mandate(self, space_id: str):
        row = self._ledger.latest_mandate(space_id)
        return (row, MandateRules.from_json(row["rules_json"])) if row else None

    def rule(self, space_id: str) -> BagRule | None:
        got = self.mandate(space_id)
        return got[1].bag if got else None

    def blocked(self, space_id: str) -> str | None:
        if Path(self._settings.kill_switch_file).exists():
            return "kill_switch"
        if self._ledger.is_paused(space_id):
            return "agent_paused"
        if self.store.paused(space_id):
            return "bag_paused"
        return None

    # ------------------------------------------------------------------ la regla (parte del plan firmado)
    def set_rule(self, space_id: str, rule: BagRule | None, session_id: str | None) -> int:
        """Firma una versión nueva del plan con esta bolsa (o sin ella). Devuelve la versión."""
        got = self.mandate(space_id)
        if got is None:
            raise NoMandate()
        before = got[1].bag
        _, version = self._ledger.add_mandate(space_id=space_id, rules=got[1].model_copy(update={"bag": rule}),
                                              source="form", session_id=session_id, now=self._clock())
        if rule is None or before is None or rule.start_vault != before.start_vault:
            self.store.set_location(space_id, None, self._clock())      # la persona dijo dónde está: manda lo que dijo
        return version

    def set_paused(self, space_id: str, paused: bool) -> None:
        self.store.set_paused(space_id, paused, self._clock())

    # ------------------------------------------------------------------ la noche
    async def _read_vaults(self, space_id: str) -> list[Vault] | None:
        try:
            got = await self._vaults(space_id)
        except Exception as exc:  # noqa: BLE001  belo caído o sin permiso: sin datos no se mueve nada
            log.warning("bag_vaults_failed type=%s", type(exc).__name__)
            return None
        if got is None or not self.simulated(space_id):
            return got
        return self._after_moves(space_id, got)

    def _after_moves(self, space_id: str, vaults: list[Vault]) -> list[Vault]:
        """En la demo, las alcancías ya reflejan las noches ejecutadas (lo que salió de una entró en la otra)."""
        net: dict[str, int] = {}
        for run in self.store.executed(space_id):
            net[run.from_name or ""] = net.get(run.from_name or "", 0) - run.amount_minor
            net[run.to_name or ""] = net.get(run.to_name or "", 0) + run.amount_minor
        return [replace(v, balance=v.balance + Decimal(net[v.name]) / 100) if v.name in net and v.balance is not None
                else v for v in vaults]

    async def _fx_costs(self, vaults: list[Vault], here: Vault | None, rule: BagRule) -> dict[tuple[str, str], Decimal]:
        """Lo que cuesta cambiar de moneda dentro de belo (su bid/ask públicos frente al mid; entrar a la moneda y salir de ella),
        por cada moneda distinta de los dólares que el perfil podría tocar. Solo el perfil que sale de los dólares lo necesita.
        Lo que no se pudo leer no aparece: el criterio de ese tramo queda como siempre y el texto dice que belo muestra el
        costo."""
        policy = PROFILE_POLICIES.get(rule.profile)
        if self._fx_cost is None or policy is None or policy.min_gain_other_currency is None:
            return {}
        costs: dict[tuple[str, str], Decimal] = {}
        for v in vaults:
            cur = (v.currency or "").upper()
            if not cur or cur in DOLLAR_CURRENCIES:
                continue
            for leg, direction in (("to", "buy"), ("from", "sell")):
                if (cur, leg) in costs or (leg == "from" and (here is None or here.currency is None or
                                                              here.currency.upper() != cur)):
                    continue
                try:
                    got = await self._fx_cost(cur, direction)
                except Exception as exc:  # noqa: BLE001  una lectura de referencia nunca rompe la noche
                    log.warning("bag_fx_cost_failed type=%s", type(exc).__name__)
                    got = None
                if got is not None:
                    costs[(cur, leg)] = got
        return costs

    def _here(self, space_id: str, rule: BagRule, rules: MandateRules, vaults: list[Vault]) -> Vault | None:
        name = self.store.location(space_id) or rule.start_vault or rules.savings.goal_name
        return find_vault(vaults, name)

    def _record(self, space_id: str, night: date, rule: BagRule, mode: str, d: BagDecision | None, text: str) -> RunRecord:
        def rate(v: Vault | None) -> str | None:
            return None if v is None or v.rate_pct is None else str(v.rate_pct)

        src, dst = (d.source, d.target) if d and d.moves else (d.source if d else None, None)
        return RunRecord(
            id=new_id(), space_id=space_id, night=night.isoformat(), ran_at=iso(self._clock()), mode=mode,
            reason=d.reason if d else "no_data", profile=rule.profile, bag_minor=rule.amount_minor,
            amount_minor=d.amount_minor if d and d.moves else 0,
            from_name=src.name if src else None, from_currency=src.currency if src else None, from_rate=rate(src),
            to_name=dst.name if dst else None, to_currency=dst.currency if dst else None, to_rate=rate(dst),
            gain_pct=str(d.gain_pct) if d and d.moves and d.gain_pct is not None else None,
            extra_monthly_minor=d.extra_monthly_minor if d and d.moves else None,
            fx_risk=bool(d and d.moves and d.fx_risk), same_currency=bool(d and d.moves and d.same_currency),
            simulated=self.simulated(space_id), text=text)

    async def run(self, space_id: str, *, night: date | None = None) -> RunRecord | None:
        """Una noche de Elo. None si no hay bolsa, si Elo está detenido o si esa noche ya corrió. `night` es el día local
        al que pertenece (por defecto hoy); la demo lo adelanta para poder repetir la noche."""
        got = self.mandate(space_id)
        if got is None or got[1].bag is None or self.blocked(space_id) is not None:
            return None
        rule, rules = got[1].bag, got[1]
        night = night or self._local_now(space_id).date()
        async with self._locks.setdefault(space_id, asyncio.Lock()):
            if self.store.run_for(space_id, night.isoformat()) is not None:
                return None
            analyze = can_analyze_bag(self._capabilities(space_id))
            vaults = await self._read_vaults(space_id) if analyze else None
            if vaults is None:
                run = self._record(space_id, night, rule, "no_data", None, texts.NO_DATA if analyze else texts.NO_PERMISSION)
            else:
                here = self._here(space_id, rule, rules, vaults)
                d = decide_bag(vaults, here, rule.amount_minor, rule.profile, await self._fx_costs(vaults, here, rule))
                if not d.moves:
                    run = self._record(space_id, night, rule, "none", d, texts.nothing(d, rule.profile))
                elif self.simulated(space_id):
                    run = self._record(space_id, night, rule, "executed", d, texts.executed(d, rule.profile))
                else:
                    run = self._record(space_id, night, rule, "proposed", d, texts.proposed(d, rule.profile))
            if not self.store.add_run(run):
                return None
            if run.mode == "executed":
                self.store.set_location(space_id, run.to_name, self._clock())
            return run

    def _is_due(self, space_id: str, rule: BagRule, signed_at: datetime) -> date | None:
        """La noche que toca correr ahora (su día local) o None: ya pasó la hora, toca por la frecuencia, el plan que la
        trae se firmó antes de esa hora (una bolsa nueva trabaja desde la noche siguiente) y esa noche no corrió."""
        now = self._local_now(space_id)
        today = now.date()
        at = time.fromisoformat(rule.run_at)
        scheduled = datetime.combine(today, at, tzinfo=self._tz(space_id))
        if now < scheduled or scheduled <= signed_at:
            return None
        if rule.frequency == "weekly" and today.isoweekday() != WEEKLY_ISO_DAY:
            return None
        return None if self.store.run_for(space_id, today.isoformat()) is not None else today

    async def run_if_due(self, space_id: str) -> RunRecord | None:
        got = self.mandate(space_id)
        if got is None or got[1].bag is None:
            return None
        night = self._is_due(space_id, got[1].bag, parse_iso(got[0]["signed_at"]))
        return await self.run(space_id, night=night) if night is not None else None

    # ------------------------------------------------------------------ el reporte de la mañana
    def _report_due(self, run: RunRecord) -> datetime:
        ran = parse_iso(run.ran_at)
        morning = datetime.combine(date.fromisoformat(run.night), time(self._settings.bag_report_hour),
                                   tzinfo=self._tz(run.space_id))
        return max(ran, morning)

    async def deliver_reports(self, space_id: str, *, immediate: bool = False) -> int:
        """Avisa por Telegram de las noches con algo que contar, UNA vez cada una: una noche sin chat vinculado espera
        (hasta `REPORT_MAX_AGE`), una propuesta idéntica a la ya avisada no se repite y una noche sin movimiento no
        escribe nada. `immediate` (la demo) ignora la hora de la mañana."""
        now, sent = self._clock(), 0
        for run in self.store.unreported(space_id):
            due = self._report_due(run)
            if not immediate and now < due:
                continue
            if not immediate and now - due > REPORT_MAX_AGE:
                self.store.mark_reported(run.id, "expired", now)
                continue
            last = self.store.last_proposal_sent(space_id) if run.mode == "proposed" else None
            if last is not None and last.move_key == run.move_key:
                self.store.mark_reported(run.id, "repeated", now)
                continue
            if await self._notifier.bag_reported(space_id, run.text):
                self.store.mark_reported(run.id, "sent", now)
                sent += 1
        return sent

    async def tick(self, space_id: str) -> None:
        """Lo que el scheduler hace por espacio: la noche si toca y el aviso si ya es de mañana."""
        await self.run_if_due(space_id)
        await self.deliver_reports(space_id)

    # ------------------------------------------------------------------ demo
    async def simulate_night(self, space_id: str, session_id: str | None, default_rule: BagRule) -> dict:
        """«Simular noche de Elo»: corre la noche en el acto. Sin bolsa en el plan, firma la de ejemplo; con bolsa, usa la
        suya. Cada pulsación es la noche siguiente a la última que corrió. Lanza `BagBlocked` si Elo está detenido."""
        if self.rule(space_id) is None:
            self.set_rule(space_id, default_rule, session_id)
        reason = self.blocked(space_id)
        if reason is not None:
            raise BagBlocked(reason)
        today = self._local_now(space_id).date()
        last = self.store.latest(space_id)
        night = today if last is None else max(today, date.fromisoformat(last.night) + timedelta(days=1))
        run = await self.run(space_id, night=night)
        if run is None:
            raise BagBlocked("bag_paused")
        await self.deliver_reports(space_id, immediate=True)
        if self.store.report_status(run.id) is None:         # sin chat vinculado: el reporte de un botón no espera a otro día
            self.store.mark_reported(run.id, "expired", self._clock())
        reportable = run.mode in ("executed", "proposed")
        return {"run": self.run_json(run), "report": run.text if reportable else None,
                "sent_to_telegram": self.store.report_status(run.id) == "sent"}

    # ------------------------------------------------------------------ vistas
    def run_json(self, run: RunRecord) -> dict:
        def vault(name, currency, rate):
            return None if name is None else {"name": name, "currency": currency, "rate_pct": rate}

        moved = run.mode in ("executed", "proposed")
        return {
            "id": run.id, "night": run.night, "ran_at": run.ran_at, "mode": run.mode, "reason": run.reason,
            "text": run.text, "profile": run.profile, "simulated": run.simulated,
            "amount": _usd(run.amount_minor) if moved else None,
            "from": vault(run.from_name, run.from_currency, run.from_rate),
            "to": vault(run.to_name, run.to_currency, run.to_rate) if moved else None,
            "gain_points": run.gain_pct,
            "extra_monthly": _usd(run.extra_monthly_minor) if run.extra_monthly_minor is not None else None,
            "fx_risk": run.fx_risk, "awaiting_code": run.mode == "proposed",
            "status": texts.AWAITING_CODE if run.mode == "proposed" else None,
            "reported": self.store.report_status(run.id) == "sent",
        }

    def _next_run(self, space_id: str, rule: BagRule) -> str | None:
        now, at = self._local_now(space_id), time.fromisoformat(rule.run_at)
        tz = self._tz(space_id)
        day = now.date()
        for _ in range(9):
            slot = datetime.combine(day, at, tzinfo=tz)
            if slot > now and (rule.frequency == "daily" or day.isoweekday() == WEEKLY_ISO_DAY) \
                    and self.store.run_for(space_id, day.isoformat()) is None:
                return iso(slot.astimezone(self._clock().tzinfo))
            day += timedelta(days=1)
        return None

    def profiles_json(self) -> list[dict]:
        return [{"key": p, "title": texts.PROFILE_TITLE[p],
                 "summary": texts.profile_summary(p, PROFILE_POLICIES[p].min_gain_dollars,
                                                  PROFILE_POLICIES[p].min_gain_other_currency),
                 "min_gain_points": str(PROFILE_POLICIES[p].min_gain_dollars),
                 "min_gain_other_currency_points": None if PROFILE_POLICIES[p].min_gain_other_currency is None
                 else str(PROFILE_POLICIES[p].min_gain_other_currency)} for p in PROFILES]

    def view(self, space_id: str) -> dict:
        got = self.mandate(space_id)
        rule = got[1].bag if got else None
        runs = self.store.recent(space_id)
        return {
            "has_plan": got is not None, "configured": rule is not None,
            "bag": None if rule is None else {"amount": _usd(rule.amount_minor), "amount_minor": rule.amount_minor,
                                               "profile": rule.profile, "frequency": rule.frequency,
                                               "run_at": rule.run_at, "start_vault": rule.start_vault},
            "mode": self.mode(space_id), "paused": self.store.paused(space_id),
            "agent_paused": self._ledger.is_paused(space_id),
            "global_kill_switch": Path(self._settings.kill_switch_file).exists(),
            "location": self.store.location(space_id), "timezone": self._space(space_id)["timezone"],
            "next_run": self._next_run(space_id, rule) if rule and not self.blocked(space_id) else None,
            "profiles": self.profiles_json(), "risk_line": texts.RISK_LINE,
            "last": self.run_json(runs[0]) if runs else None, "runs": [self.run_json(r) for r in runs],
        }
