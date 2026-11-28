"""Arma los tipos del contrato (api-contract §3) desde el registro. Solo lectura."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from apoyo.belo import mcp_normalize as norm
from apoyo.belo.mcp_link import PermissionMissing, ReauthRequired
from apoyo.demo import persona_info
from apoyo.domain import MandateRules, Money, floor_bps, iso, parse_iso
from apoyo.domain import types as t
from apoyo.domain.timeutil import business_month, local_hhmm, local_stamp, month_bounds_utc
from apoyo.explain import (
    ExplanationFields,
    cut_text,
    month_simple,
    render,
    rule_text,
    rules_plain,
    trim_text,
)
from apoyo.pipeline import move_to_dict
from apoyo.ledger.destinations import DestinationRepo

from .deps import Container
from .expense_view import breakdown, total_usd

log = logging.getLogger("apoyo.presenter")
_FALLBACK_NOTE = " · cotización de respaldo"
_STATIC_NOTE = " · cotización de respaldo: tasa fija de ejemplo, no es de Belo"
_NO_PAIR_SOURCES = ("simulated_fixed", "static_fallback")
_YIELD_LABEL = "Rendimiento generado este mes · variable, puede bajar"
_REAL_YIELD_LABEL = "Rendimiento de tus alcancías en belo · variable, puede bajar"


def _fx_note(source: str | None) -> str | None:
    return {"belo_public_api_fallback": _FALLBACK_NOTE, "static_fallback": _STATIC_NOTE}.get(source or "")


def _usd(minor: int) -> dict:
    return Money(minor, "USD").to_dict()


def mask_address(addr: str) -> str:
    if ":" in addr:
        addr = addr.split(":", 1)[1]
    return addr if len(addr) <= 4 else "*" * min(len(addr) - 4, 8) + addr[-4:]


def destination_json(row, verification: dict | None = None) -> dict | None:
    if row is None:
        return None
    out = {"id": row["id"], "beneficiary_id": row["beneficiary_id"], "kind": row["kind"], "label": row["label"],
           "masked_address": mask_address(row["address_normalized"]), "provenance": row["provenance"],
           "replaces_destination_id": row["replaces_destination_id"]}
    if verification is not None:
        out["verification"] = verification
    return out


class Presenter:
    def __init__(self, c: Container) -> None:
        self.c = c
        self.L = c.ledger

    def _tz(self, space_id: str) -> str:
        return self.L.space(space_id)["timezone"]

    # ------------------------------------------------------------------ datos reales de belo
    def is_real(self, space_id: str) -> bool:
        """¿Los datos de este espacio vienen de belo (cuenta propia vinculada)? La demo y lo no vinculado, nunca."""
        return self.c.real is not None and self.c.real.active(space_id)

    def _proposal_cut(self, cut_run_id: str) -> bool:
        return self.c.real is not None and self.c.real.proposals.is_proposal_cut(cut_run_id)

    async def refresh_real(self, space_id: str) -> None:
        """Al abrir el panel: trae lo nuevo de belo (caché de 60 s) y categoriza los gastos. Un fallo no rompe la
        lectura: se muestra lo ya observado."""
        if not self.is_real(space_id):
            return
        await self.c.pipeline.observer.sync(space_id)
        if self.c.expenses is not None:
            await self.c.expenses.ingest(space_id)

    # ------------------------------------------------------------------ destinos y beneficiarios
    def dest_json(self, row) -> dict | None:
        """`Destination` del contrato: con su estado de verificación al instante de la lectura."""
        if row is None:
            return None
        return destination_json(row, DestinationRepo(self.L).verification(row["id"], self.c.clock()).to_json())

    def beneficiary_json(self, space_id: str, b) -> dict:
        """`Beneficiary`: solo sus destinos vigentes; `telegram_linked` lo dice quien emite las invitaciones."""
        repo = DestinationRepo(self.L)
        return {"id": b["id"], "display_name": b["display_name"], "relationship": b["relationship"],
                "telegram_linked": self.c.invites.is_linked(space_id, b["id"]),
                "destinations": [self.dest_json(d) for d in repo.current_destinations(space_id, b["id"])]}

    # ------------------------------------------------------------------ mandato
    def mandate_rules(self, space_id: str) -> tuple[object, MandateRules] | None:
        row = self.L.latest_mandate(space_id)
        return (row, MandateRules.from_json(row["rules_json"])) if row else None

    def mandate_json(self, space_id: str, row) -> dict:
        rules = MandateRules.from_json(row["rules_json"])
        names = {b["id"]: b["display_name"] for b in self.L.beneficiaries(space_id)}
        return {"version": row["version"], "rules": json.loads(rules.canonical_json()), "source": row["source"],
                "signed_at": row["signed_at"], "rules_plain": rules_plain(rules, names, self._tz(space_id))}

    def mandate_view(self, space_id: str) -> dict:
        row = self.L.latest_mandate(space_id)
        repo = DestinationRepo(self.L)
        return {
            "mandate": self.mandate_json(space_id, row) if row else None,
            "beneficiaries": [self.beneficiary_json(space_id, b) for b in self.L.beneficiaries(space_id)],
            "own_destinations": [self.dest_json(d) for d in repo.current_destinations(space_id, None)],
            "timezone": self._tz(space_id),
            "latest_draft": self.latest_draft(space_id, row),
        }

    def latest_draft(self, space_id: str, signed) -> dict | None:
        """El borrador de Telegram más nuevo, solo si es posterior a la firma vigente (si no, ya se resolvió)."""
        d = self.L.telegram.latest_draft(space_id)
        if d is None or (signed is not None and d["created_at"] <= signed["signed_at"]):
            return None
        return {"id": d["id"], "channel": d["channel"], "created_at": d["created_at"],
                "draft": json.loads(d["draft_json"])}

    # ------------------------------------------------------------------ intenciones
    async def goal_amount(self, space_id: str) -> Money:
        for b in await self.c.reader.get_balances(space_id):
            if b.pocket == "goal":
                return Money(b.amount_minor, b.currency)
        return Money(0, "USDT")

    def intent_json(self, intent_id: str, goal_progress: str | None = None) -> dict:
        L, c = self.L, self.c
        now = c.clock()
        r = L.intent(intent_id)
        status = L.status_of(intent_id, now)
        start = L.start_for_intent(intent_id)
        result = L.last_result_for_start(start["id"]) if start else None
        if status == "unknown" and result is None and start and (now - parse_iso(start["started_at"])).total_seconds() < 30:
            status = "executing"
        verdict = L.latest_verdict(intent_id)
        approval = L.approval_for_intent(intent_id)
        dest = L.destination(r["destination_id"])
        ben = L.beneficiary(r["beneficiary_id"]) if r["beneficiary_id"] else None
        mandate = MandateRules.from_json(L.mandate_by_id(r["mandate_version_id"])["rules_json"])
        space = L.space(r["space_id"])

        fx = None
        if r["fx_rate"]:
            fx = {"rate": r["fx_rate"], "pair_code": "USDT/ARS" if r["pay_currency"] == "ARS" and r["fx_source"] not in _NO_PAIR_SOURCES else None,
                  "source": r["fx_source"], "fetched_at": None}
        approval_json = None
        if approval:
            decision = approval["decision"]
            decided_via = approval["channel"]
            expires = parse_iso(approval["expires_at"])
            if decision is None and now > expires:
                decision, decided_via = "expired", "system"
            approval_json = {"id": approval["id"], "expires_at": approval["expires_at"],
                             "expires_local": local_hhmm(expires, space["timezone"]),
                             "seconds_left": max(0, int((expires - now).total_seconds())),
                             "window_minutes": mandate.approval_window_minutes, "decision": decision,
                             "decided_via": decided_via}
        execution = None
        if result:
            execution = {"outcome": result["outcome"], "provider_ref": result["provider_ref"],
                         "recorded_at": result["recorded_at"],
                         "rail": json.loads(result["rail_json"]) if result["rail_json"] else None}
        proposal_cut = self._proposal_cut(L.plan(r["plan_id"])["cut_run_id"])
        team = L.is_team_intent(r)
        text, template_id = self._explain(r, status, dest, ben, approval, verdict, mandate, space, goal_progress,
                                          proposal_cut, team)
        return {
            "id": r["id"], "cut_run_id": L.plan(r["plan_id"])["cut_run_id"], "plan_id": r["plan_id"],
            "kind": r["kind"], "team": team, "status": status, "obligation_month": r["obligation_month"],
            "pay": Money(r["pay_amount_minor"], r["pay_currency"]).to_dict(),
            "debit": _usd(r["amount_minor"]), "fx": fx,
            "beneficiary": {"id": ben["id"], "display_name": ben["display_name"]} if ben else None,
            "destination": self.dest_json(dest), "purpose": r["purpose"],
            "verdict": None if not verdict else {
                "outcome": verdict["outcome"], "primary_code": verdict["primary_code"],
                "codes": json.loads(verdict["codes_json"]), "evaluated_at": verdict["evaluated_at"]},
            "approval": approval_json, "execution": execution,
            "explanation": {"text": text, "template_id": template_id, "rewritten_by_llm": False},
            "created_at": r["created_at"],
        }

    def _explain(self, r, status, dest, ben, approval, verdict, mandate: MandateRules, space,
                 goal_progress: str | None, proposal_cut: bool = False, team: bool = False) -> tuple[str, str]:
        kind = r["kind"]
        if status == "proposed":
            template = {"own_payment": "own_payment.proposed", "support_transfer": "support.proposed",
                        "savings_conversion": "savings.proposed"}[kind]
            template = "team.proposed" if team else template
        elif status == "expired" and proposal_cut and approval is None:
            template = "any.proposal_expired"
        elif status == "executed":
            template = {"own_payment": "own_payment.executed", "support_transfer": "support.executed",
                        "savings_conversion": "savings.executed"}[kind]
            template = "team.executed" if team else template
        elif status == "pending_approval":
            template = "team.pending_approval" if team else "support.pending_approval"
        elif status == "blocked":
            template = "any.blocked"
        else:
            template = {"unknown": "any.unknown", "executing": "any.unknown", "failed": "any.failed",
                        "rejected": "any.rejected", "expired": "any.expired", "queued": "any.queued"}[status]

        code = verdict["primary_code"] if verdict else t.WITHIN_MANDATE
        approved = bool(approval and approval["decision"] == "approved")
        if approved:
            code = t.NEEDS_APPROVAL_ABOVE_THRESHOLD
        text_rule = rule_text(code, mandate) + (" Lo aprobaste tú." if approved else "")
        counterpart = dest["label"] if dest else "un destino sin registrar"
        if kind == "savings_conversion":
            counterpart = f"tu meta «{mandate.savings.goal_name}»"
        reason = ""
        method = None
        if kind == "own_payment":
            due = next((o.due_day for o in mandate.obligations if o.key == r["obligation_key"]), None)
            reason = f"es tu pago fijo del día {due}" if due else "es tu pago fijo"
            method = "con tu Visa virtual" if dest and dest["kind"] == "biller" and not proposal_cut else None
        elif kind == "support_transfer":
            reason = "es tu apoyo mensual"
            method = None if proposal_cut else "por transferencia (simulada) al destino registrado"
        expires_local = None
        if approval:
            expires_local = local_hhmm(parse_iso(approval["expires_at"]), space["timezone"])
        fields = ExplanationFields(
            template_id=template,
            amount_local=Money(r["pay_amount_minor"], r["pay_currency"]).display,
            amount_usd=Money(r["amount_minor"], "USD").display,
            counterpart=counterpart, method=method, purpose=r["purpose"],
            beneficiary=ben["display_name"] if ben else None, reason=reason, rule_code=code, rule_text=text_rule,
            expires_local=expires_local, window=f"{mandate.approval_window_minutes} min",
            goal_progress=goal_progress if kind == "savings_conversion" else None,
            fx_note=_fx_note(r["fx_source"]))
        return render(fields), template

    async def goal_progress_text(self, space_id: str) -> str | None:
        got = self.mandate_rules(space_id)
        if not got:
            return None
        goal = await self.goal_amount(space_id)
        return f"{Money(goal.amount_minor // 10_000, 'USD').display} de {Money(got[1].savings.goal_target_minor, 'USD').display}"

    async def intents_json(self, ids: list[str], space_id: str) -> list[dict]:
        gp = await self.goal_progress_text(space_id)
        return [self.intent_json(i, gp) for i in ids]

    # ------------------------------------------------------------------ cobros, período y cortes
    def collection_json(self, row, tz: str) -> dict:
        occurred = parse_iso(row["occurred_at"])
        out = {"movement_id": row["id"], "amount": _usd(row["amount_minor"]), "payer_label": row["counterparty"],
               "occurred_at": row["occurred_at"], "occurred_local": local_stamp(occurred, tz)}
        if row["provider"] == "mcp" and row["provider_ref"]:
            out["belo_ref"] = row["provider_ref"]            # el id del movimiento en belo: abre su detalle y estado
        return out

    def next_cut_json(self, space_id: str) -> dict | None:
        now = self.c.clock()
        nxt = self.c.pipeline.next_cut(space_id, now)
        if nxt is None:
            return None
        at, trigger = nxt
        return {"scheduled_for": iso(at), "scheduled_local": local_stamp(at, self._tz(space_id)), "trigger": trigger,
                "seconds_left": max(0, int((at - now).total_seconds()))}

    async def period(self, space_id: str) -> dict:
        L, c = self.L, self.c
        await c.pipeline.observer.sync(space_id)
        await self.refresh_real(space_id)
        now, tz = c.clock(), self._tz(space_id)
        rows = L.unplanned_incomes(space_id)
        month = business_month(now, tz)
        got = self.mandate_rules(space_id)
        preview = None
        if rows:
            pv = await c.pipeline.preview(space_id, now)
            if pv is not None:
                preview = {"option_key": pv.option_key, "moves": [move_to_dict(m) for m in pv.moves],
                           "buffer_reserved": pv.buffer_reserved.to_dict(), "trimmed": pv.trimmed}
        covered = L.covered_obligations(space_id, now)
        last = L.last_planned_cut_at(space_id)
        return {
            "last_cut_at": iso(last) if last else None,
            "period_start": self._period_start(space_id, last, month, tz),
            "collections": [self.collection_json(r, tz) for r in rows],
            "collected": _usd(sum(r["amount_minor"] for r in rows)),
            "next_cut": self.next_cut_json(space_id),
            "preview": preview,
            "month_progress": {
                "month": month, "collected_month": _usd(L.income_month_total(space_id, month, tz)),
                "expected_month": _usd(got[1].expected_monthly_income_minor if got else 0),
                "obligations_covered": sum(1 for o in got[1].obligations if (o.key, month) in covered) if got else 0,
                "obligations_total": len(got[1].obligations) if got else 0},
        }

    def _period_start(self, space_id: str, last: datetime | None, month: str, tz: str) -> str:
        """Dónde empieza el período en curso: el último corte; sin cortes, el inicio del mes o la firma del plan
        (lo que ocurra después), para que la barra de avance exista desde el primer día."""
        if last:
            return iso(last)
        start = month_bounds_utc(month, tz)[0]
        first = self.L.first_mandate(space_id)
        return max(start, first["signed_at"]) if first else start

    def cut_explanation(self, row, plan, intent_ids: list[str]) -> str:
        L = self.L
        space_id, tz = row["space_id"], self._tz(row["space_id"])
        cut_local = local_stamp(parse_iso(row["scheduled_for"]), tz)
        if row["outcome"] != "planned":
            return cut_text(outcome=row["outcome"], cut_local=cut_local)
        rules = MandateRules.from_json(L.mandate_by_id(row["mandate_version_id"])["rules_json"])
        intents = [L.intent(i) for i in intent_ids]
        team_ids = L.team_beneficiary_ids(space_id)
        is_team = lambda i: L.is_team_intent(i, team_ids)  # noqa: E731
        total = lambda kind: sum(i["amount_minor"] for i in intents if i["kind"] == kind and not is_team(i))  # noqa: E731
        team_total = sum(i["amount_minor"] for i in intents if is_team(i))
        statuses = L.intent_statuses(self.c.clock(), space_id=space_id)
        pending = []
        for i in intents:
            if statuses.get(i["id"]) == "pending_approval":
                ben = L.beneficiary(i["beneficiary_id"]) if i["beneficiary_id"] else None
                pending.append(f"{Money(i['amount_minor'], 'USD').display} para {ben['display_name'] if ben else 'tu beneficiario'}")
        trim = None
        sent = wanted = None
        if plan["reason_code"] == "SUPPORT_TRIMMED":
            option = next(o for o in json.loads(plan["options_json"]) if o["option_key"] == plan["chosen_option_key"])
            wanted = Money(option["support_wanted"]["amount_minor"], "USD").display
            sent = Money(total("support_transfer"), "USD").display
            month_base = L.planned_base_month(space_id, row["business_month"], through=row["scheduled_for"])
            before = [b for b in rules.priority_order[:rules.priority_order.index("support")]
                      if b != "team" or team_total]       # «tu equipo» solo cuenta si este corte le pagó algo
            trim = trim_text(plan["trim_reason"], cap=Money(floor_bps(month_base, rules.support_cap_income_bps), "USD").display,
                             buckets_before=before)
        proposal = self._proposal_cut(row["id"])
        return cut_text(
            outcome="planned", cut_local=cut_local, proposal=proposal, base=Money(row["base_minor"], "USD").display,
            own=Money(total("own_payment"), "USD").display, support=Money(total("support_transfer"), "USD").display,
            buffer=Money(plan["buffer_reserved_minor"], "USD").display,
            saved=Money(total("savings_conversion"), "USD").display,
            pending_text=" y ".join(pending) if pending else None, support_sent=sent, support_wanted=wanted, trim=trim,
            team=Money(team_total, "USD").display if team_total else None)

    def cut_brief(self, row) -> dict:
        L = self.L
        space_id, tz = row["space_id"], self._tz(row["space_id"])
        plan = L.plan_for_cut(row["id"])
        ids = L.plan_intent_ids(plan["id"]) if plan else []
        statuses = L.intent_statuses(self.c.clock(), space_id=space_id)
        scheduled = parse_iso(row["scheduled_for"])
        return {
            "id": row["id"], "scheduled_for": row["scheduled_for"], "scheduled_local": local_stamp(scheduled, tz),
            "trigger": row["trigger"], "recorded_at": row["recorded_at"], "outcome": row["outcome"],
            "base": _usd(row["base_minor"]), "plan_id": plan["id"] if plan else None,
            "pending_approvals": sum(1 for i in ids if statuses.get(i) == "pending_approval"),
            "explanation": self.cut_explanation(row, plan, ids),
        }

    async def cut_json(self, row) -> dict:
        L = self.L
        plan = L.plan_for_cut(row["id"])
        ids = L.plan_intent_ids(plan["id"]) if plan else []
        tz = self._tz(row["space_id"])
        out = self.cut_brief(row)
        out.update({
            "started_at": row["started_at"], "error_code": row["error_code"],
            "collections": [self.collection_json(m, tz) for m in L.cut_income_rows(row["id"])],
            "buffer_reserved": _usd(plan["buffer_reserved_minor"] if plan else 0),
            "choice": None if plan is None else {
                "option_key": plan["chosen_option_key"], "chosen_by": plan["chosen_by"],
                "reason_code": plan["reason_code"], "trim_reason": plan["trim_reason"]},
            "intents": await self.intents_json(ids, row["space_id"]),
        })
        return out

    # ------------------------------------------------------------------ estado
    async def real_yield_json(self, space_id: str, month: str) -> dict:
        """Rendimiento REAL de las alcancías de belo (`belo_get_vault`), con su estado: `ok`, `no_vaults`,
        `missing_permission` o `unavailable`. Los montos viajan como strings decimales; el total del mes suma solo
        alcancías en dólares digitales (USD, USDT, USDC)."""
        real = self.c.real
        status, vaults, total = "ok", [], Decimal(0)
        try:
            got = await real.vault_yields(space_id)
        except PermissionMissing:
            status, got = "missing_permission", None
        except ReauthRequired:
            status, got = "unavailable", None
        except Exception as exc:  # noqa: BLE001
            log.warning("belo_yield_failed %s", type(exc).__name__)
            status, got = "unavailable", None
        if got is not None:
            vaults = [{"name": v["name"], "currency": v["currency"], "rate": v["rate"], "balance": v["balance"],
                       "earned_today": v["earned"]["today"] if v["earned"] else None,
                       "earned_month": v["earned"]["month"] if v["earned"] else None,
                       "earned_total": v["earned"]["total"] if v["earned"] else None} for v in got["vaults"]]
            status = "ok" if vaults else "no_vaults"
            for v in vaults:
                amount = norm.to_decimal(v["earned_month"])
                if v["currency"] in norm.DOLLAR_CURRENCIES and amount is not None:
                    total += amount
        return {"amount": Money(int((total * 10 ** 6).to_integral_value(rounding=ROUND_DOWN)), "USDT").to_dict(),
                "month": month, "simulated": False, "as_of": iso(self.c.clock()), "label": _REAL_YIELD_LABEL,
                "data_source": "belo_real",
                "real": {"status": status, "vaults": vaults, "total_month": norm.amount_str(total), "currency": "USD",
                         "partial": bool(got and got["partial"])}}

    async def yield_json(self, space_id: str, month: str) -> dict | None:
        """Rendimiento de la meta, aparte de toda cuenta. Con el vínculo de belo activo es el real de las alcancías; si
        no, el del simulador. El lector nunca lanza; si algo falla, no se muestra."""
        if self.c.real is not None and self.c.real.linked(space_id):
            return await self.real_yield_json(space_id, month)
        try:
            got = await self.c.reader.get_goal_yield(space_id, month)
        except Exception:
            return None
        if got is None:
            return None
        label = _YIELD_LABEL + (" · simulado" if got.simulated else "")
        return {"amount": Money(got.amount_minor, got.currency).to_dict(), "month": month, "simulated": got.simulated,
                "as_of": iso(got.as_of), "label": label}

    def month_figures(self, space_id: str, month: str) -> dict:
        L, now = self.L, self.c.clock()
        tz = self._tz(space_id)
        rows = L.intents_with_status(space_id, now, month)
        counting = [r for r in rows if r["status"] in t.COUNTING_STATUSES]
        got = self.mandate_rules(space_id)
        cap_bps = got[1].support_cap_income_bps if got else 0
        # el tope sale de lo cobrado y repartido en el mes; antes del primer corte del mes, del cobro esperado
        distributed = L.planned_base_month(space_id, month)
        cap_base = distributed if distributed > 0 else (got[1].expected_monthly_income_minor if got else 0)
        team_ids = L.team_beneficiary_ids(space_id)
        return {
            "collected": L.income_month_total(space_id, month, tz), "support_cap": floor_bps(cap_base, cap_bps),
            "support_committed": sum(r["amount_minor"] for r in counting
                                     if r["kind"] == "support_transfer" and not L.is_team_intent(r, team_ids)),
            "rows": rows,
        }

    async def balances(self, space_id: str, month: str) -> dict:
        L, now = self.L, self.c.clock()
        spendable = await self.c.guardian.read_balance(space_id)
        reserved = sum(r["amount_minor"] for r in L.intents_with_status(space_id, now)
                       if r["status"] in ("queued", "proposed", "pending_approval", "unknown"))
        got = self.mandate_rules(space_id)
        buffer_target = got[1].buffer_target_minor if got else 0
        free = None if spendable is None else max(0, spendable - reserved - buffer_target)
        goal = await self.goal_amount(space_id)
        target = got[1].savings.goal_target_minor if got else 0
        goal_usd = goal.amount_minor // 10_000 if goal.currency in ("USDT", "USDC") else goal.amount_minor
        progress = min(10_000, goal_usd * 10_000 // target) if target else 0
        return {
            "spendable": None if spendable is None else _usd(spendable), "reserved": _usd(reserved),
            "buffer": _usd(buffer_target), "free": None if free is None else _usd(free),
            "goal": {"name": got[1].savings.goal_name if got else "Meta", "amount": goal.to_dict(),
                     "target": _usd(target), "progress_bps": progress,
                     "yield_month": await self.yield_json(space_id, month)},
        }

    async def state(self, space_id: str) -> dict:
        L, c = self.L, self.c
        await self.refresh_real(space_id)
        now = c.clock()
        space = L.space(space_id)
        real = self.is_real(space_id)
        month = business_month(now, space["timezone"])
        fig = self.month_figures(space_id, month)
        bal = await self.balances(space_id, month)
        got = self.mandate_rules(space_id)
        statuses = L.intent_statuses(now, space_id=space_id).values()
        q = c.prices.last_quote()
        quote = None
        if q and q.bid and q.ask:
            age = (now - q.fetched_at).total_seconds()
            stale = age > c.settings.fx_fresh_seconds
            quote = {"pair_code": q.pair_code, "bid": q.bid, "ask": q.ask, "spread": q.spread,
                     "fetched_at": iso(q.fetched_at), "stale": stale,
                     "source": "belo_public_api_fallback" if stale else "belo_public_api"}
        pending_rows = L.unplanned_incomes(space_id)
        latest = L.latest_cut_run(space_id)
        tg = c.invites.telegram_status(space_id)
        return {
            "space_id": space_id, "provider": space["provider"], "persona": persona_info(space["persona_key"], space["owner_name"]),
            "simulated": space["provider"] == "simulated" and not real,
            "data_source": "belo_real" if real else "simulated", "proposal_mode": real, "paused": L.is_paused(space_id),
            "global_kill_switch": Path(c.settings.kill_switch_file).exists(), "timezone": space["timezone"],
            "balances": bal,
            "month": {"month": month, "collected": _usd(fig["collected"]),
                      "support_committed": _usd(fig["support_committed"]), "support_cap": _usd(fig["support_cap"]),
                      "saved": _usd(sum(r["amount_minor"] for r in fig["rows"]
                                        if r["status"] == "executed" and r["kind"] == "savings_conversion"))},
            "period": {"collected": _usd(sum(r["amount_minor"] for r in pending_rows)),
                       "collections_count": len(pending_rows), "next_cut": self.next_cut_json(space_id)},
            "pending_approvals": sum(1 for s in statuses if s == "pending_approval"),
            "latest_cut": self.cut_brief(latest) if latest else None,
            "quote": quote,
            "sim_rates": [{"pair": f"USD/{cur}", "rate": str(rate)} for cur, rate in c.settings.sim_fx_rates.items()
                          if cur == "PEN"],
            "llm_status": c.llm_status(),
            "mandate_version": got[0]["version"] if got else None,
            "telegram": {"mode": tg.mode, "bot_username": tg.bot_username, "owner_linked": tg.owner_linked},
        }

    # ------------------------------------------------------------------ Tu mes, en simple
    async def summary(self, space_id: str, month: str) -> dict:
        await self.refresh_real(space_id)
        L, now = self.L, self.c.clock()
        tz = self._tz(space_id)
        proposal = self.is_real(space_id)
        done = ("executed", "proposed")             # lo propuesto cuenta como repartido, rotulado como propuesta
        rows = L.intents_with_status(space_id, now, month)

        team_ids = L.team_beneficiary_ids(space_id)

        def debit(kind: str, *statuses: str, team: bool = False) -> int:
            return sum(r["amount_minor"] for r in rows if r["kind"] == kind and r["status"] in statuses
                       and L.is_team_intent(r, team_ids) == team)

        came_in = L.income_month_total(space_id, month, tz)
        own, support = debit("own_payment", *done), debit("support_transfer", *done)
        team = debit("support_transfer", *done, team=True)
        saved, buffer = debit("savings_conversion", *done), L.buffer_reserved_month(space_id, month)
        proposed = sum(r["amount_minor"] for r in rows if r["status"] == "proposed")
        pending_ok = sum(r["amount_minor"] for r in rows if r["status"] in ("pending_approval", "queued", "unknown"))
        to_split = L.unplanned_income_month_total(space_id, month, tz)
        spent_rows = L.expenses.month(space_id, month, tz)
        spent = total_usd(spent_rows)
        by_category = breakdown(spent_rows)
        free = came_in - own - team - support - saved - buffer - spent - pending_ok - to_split
        free_label = "Libre" if free >= 0 else "Usaste de lo que ya tenías"

        tag = " (propuesta)" if proposal else ""
        lines = [("came_in", "Entró", "+", came_in), ("own_payments", f"Tus pagos{tag}", "-", own)]
        if team > 0:        # solo cuando ya se le pagó a alguien del equipo: sin proyecto cobrado, Tu mes queda igual
            lines.append(("team", f"Tu equipo{tag}", "-", team))
        lines += [("support", f"Apoyo{tag}", "-", support),
                  ("saved", f"{'Ahorro' if proposal else 'Guardado'}{tag}", "-", saved),
                  ("buffer", f"Reserva{tag}", "-", buffer)]
        if spent > 0:
            lines.append(("expenses", "Gastos", "-", spent))
        if pending_ok > 0:
            lines.append(("pending_ok", "Esperan tu OK", "-", pending_ok))
        if to_split > 0:
            lines.append(("to_split", "Falta repartir", "-", to_split))

        items, by_purpose, team_payments = [], [], []
        for r in rows:
            if r["kind"] != "support_transfer" or r["status"] not in done:
                continue
            ben = L.beneficiary(r["beneficiary_id"]) if r["beneficiary_id"] else None
            name = ben["display_name"] if ben else "tu beneficiario"
            entry = {"purpose": r["purpose"] or "", "beneficiary": name,
                     "pay": Money(r["pay_amount_minor"], r["pay_currency"]).to_dict(), "debit": _usd(r["amount_minor"])}
            if L.is_team_intent(r, team_ids):
                team_payments.append(entry)
                continue
            items.append((r["purpose"] or "", name))
            by_purpose.append(entry)
        text = month_simple(
            month=month, came_in=_usd(came_in)["display"], own=_usd(own)["display"], support=_usd(support)["display"],
            support_items=items, saved=_usd(saved)["display"], buffer=_usd(buffer)["display"],
            expenses=_usd(spent)["display"] if spent > 0 else None,
            expense_items=[(d["label"], d["amount"]["display"]) for d in by_category],
            pending_ok=_usd(pending_ok)["display"] if pending_ok > 0 else None,
            to_split=_usd(to_split)["display"] if to_split > 0 else None, free_label=free_label,
            free=_usd(free)["display"], proposal=proposal, team=_usd(team)["display"] if team > 0 else None)
        return {
            "month": month, "came_in": _usd(came_in), "own_payments": _usd(own), "team": _usd(team),
            "support": _usd(support),
            "saved": _usd(saved), "buffer": _usd(buffer), "expenses": _usd(spent), "expenses_by_category": by_category,
            "pending_ok": _usd(pending_ok), "to_split": _usd(to_split),
            "free": _usd(free), "free_label": free_label, "proposed": _usd(proposed),
            "data_source": "belo_real" if proposal else "simulated", "proposal_mode": proposal,
            "lines": [{"key": k, "label": label, "sign": sign, "amount": _usd(v)} for k, label, sign, v in lines],
            "yield": await self.yield_json(space_id, month), "support_by_purpose": by_purpose,
            "team_payments": team_payments, "text": text,
        }
