"""Ayudas de los tests del bot: contenedor con Telegram falso, vínculos por invitación real y aprobaciones."""

from __future__ import annotations

import itertools
from dataclasses import replace

from apoyo.app import build_container
from apoyo.domain import iso

from . import telegram_fakes as fk

UID = itertools.count(1000)
LUCIA_CHAT = 5001
TOMAS_CHAT = 5002
GRACIELA_CHAT = 5003
STRANGER = 9999


def make_tg(settings, clock, prices, *, mode="polling", llm=None):
    s = replace(settings, telegram_mode=mode, telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot", telegram_webhook_secret="s3cr3t_ok",
                public_base_url="https://apoyo.example")
    tg, verifier, llm = fk.FakeTelegram(), fk.FakeVerifier(), llm or fk.FakeLLM()
    c, _ = build_container(s, clock=clock, prices=prices, llm=llm, telegram_api=tg, verifier=verifier)
    return c, tg, verifier, llm


def session_for(c, space_id: str) -> str:
    sid = f"sess-{next(UID)}"
    c.ledger.create_session(sid_hash=sid, space_id=space_id, csrf_hash="x", now=c.clock(), expires=c.clock())
    return sid


async def send(c, chat_id: int, text: str, **kw) -> None:
    await c.telegram_updates.handle_update(fk.message(next(UID), chat_id, text, **kw))


async def press(c, chat_id: int, data: str, **kw) -> None:
    await c.telegram_updates.handle_update(fk.callback(next(UID), chat_id, data, **kw))


def issue_token(c, space_id, role, beneficiary_id=None) -> str:
    url, _ = c.invites.issue(space_id, role=role, beneficiary_id=beneficiary_id, session_id=session_for(c, space_id))
    return url.split("start=")[1]


async def link_chat(c, space_id, chat_id, *, role="owner", beneficiary_id=None, user_id=None) -> str:
    token = issue_token(c, space_id, role, beneficiary_id)
    await send(c, chat_id, f"/start {token}", user_id=user_id)
    return token


def beneficiary_ids(c, space_id) -> dict[str, str]:
    return {b["display_name"]: b["id"] for b in c.ledger.beneficiaries(space_id)}


def links(c) -> list:
    return c.ledger._all("SELECT * FROM telegram_links ORDER BY rowid")


async def aprobacion_pendiente(c, space_id: str) -> tuple[str, str]:
    """Una aprobación abierta del apoyo a Tomás, armada sobre el registro (corte, plan, intención y veredicto) y
    con saldo en la cuenta. Devuelve (approval_id, intent_id)."""
    L, now = c.ledger, c.clock()
    await c.controls.inject_income(space_id, 200_000, "USD", "r1")
    await c.guardian.observer.sync(space_id)
    mandate = L.latest_mandate(space_id)
    tomas = beneficiary_ids(c, space_id)["Tomás"]
    dest = L._one("SELECT id FROM destinations WHERE beneficiary_id=?", tomas)["id"]
    cut = L.insert_cut_run(space_id=space_id, scheduled_for=now, trigger="schedule", demo_request_id=None,
                           mandate_version_id=mandate["id"], outcome="planned", base_minor=200_000,
                           business_month="2026-11", error_code=None, started_at=now, recorded_at=now)
    plan = L.insert_plan(space_id=space_id, cut_run_id=cut, mandate_version_id=mandate["id"], base_minor=200_000,
                         buffer_reserved=30_000, options=[], chosen_key="as_mandated", chosen_by="single_option",
                         reason_code="AS_MANDATED", trim_reason=None, llm_outcome=None, llm_error_type=None, now=now)
    iid = L.insert_intent(space_id=space_id, plan_id=plan, mandate_version_id=mandate["id"], kind="support_transfer",
                          beneficiary_id=tomas, destination_id=dest, amount_minor=11_429, currency="USD",
                          pay_amount_minor=20_000_000, pay_currency="ARS", fx_rate="1750", fx_source="simulated_fixed",
                          purpose="cuota de la facultad", business_month="2026-11",
                          idempotency_key=f"{plan}:tomas", created_at=iso(now))
    verdict = await c.guardian.evaluate_initial(iid)
    assert verdict.outcome == "needs_approval", verdict
    return L.approval_for_intent(iid)["id"], iid


def decision_rows(c):
    return [dict(r) for r in c.ledger._all("SELECT * FROM approval_decisions")]
