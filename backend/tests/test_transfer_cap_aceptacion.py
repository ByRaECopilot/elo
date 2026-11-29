"""Tope configurable de las transferencias y aceptación escrita para aprobar una transferencia real a otra cuenta.

Sin `ORDERS_TRANSFER_CAP_MINOR` no hay tope; con la variable rige el tope por operación y por día. El cambio de moneda no lo usa:
conserva su tope fijo. Aprobar una transferencia real exige la frase «Acepto transferir XXX USDT a otras cuentas»: sin ella, o
con otra, nada se confirma en belo.
"""

from __future__ import annotations

import pytest

from apoyo.api import DecisionBody
from apoyo.api.presenter import Presenter
from apoyo.config import ConfigError, Settings
from apoyo.domain.ports import TelegramActor, WebActor
from apoyo.domain.types import TransferAcceptanceRequired
from apoyo.transfers import SWAP_CAP_MINOR

from . import telegram_fakes as fk
from .telegram_helpers import LUCIA_CHAT, link_chat, press, send, session_for
from .test_transferencias import World, real_world


# ------------------------------------------------------------------ configuración
def test_sin_la_variable_no_hay_tope(monkeypatch, settings):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.delenv("ORDERS_TRANSFER_CAP_MINOR", raising=False)
    assert Settings.from_env().orders_transfer_cap_minor is None
    assert settings.orders_transfer_cap_minor is None


def test_con_la_variable_rige_ese_tope(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("ORDERS_TRANSFER_CAP_MINOR", "2500")
    assert Settings.from_env().orders_transfer_cap_minor == 2500


@pytest.mark.parametrize("bad", ["0", "-5", "1.5", "abc"])
def test_una_variable_invalida_impide_arrancar(monkeypatch, bad):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("ORDERS_TRANSFER_CAP_MINOR", bad)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_un_tope_no_positivo_no_pasa_la_validacion(settings):
    from dataclasses import replace
    with pytest.raises(ConfigError):
        replace(settings, orders_transfer_cap_minor=0).validate_for_startup()


# ------------------------------------------------------------------ el tope
async def test_sin_tope_una_transferencia_grande_se_arma(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 3 dólares a Arjun", amount=3)
    assert out.kind == "approval", out.text
    assert w.belo.count("belo_preview_transfer") == 1


async def test_sin_tope_el_dia_no_se_agota(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    for _ in range(2):
        out = await w.order("Paga 2 dólares a Arjun", amount=2)
        assert out.kind == "approval", out.text
        await approve(w, out, phrase="Acepto transferir 2.00 USDT a otras cuentas")
    assert w.belo.count("belo_confirm_transfer") == 2


async def test_con_la_variable_rige_el_tope_por_operacion(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=250)
    assert (await w.order("Paga 3 dólares a Arjun", amount=3)).kind == "blocked"
    assert w.belo.calls == []
    assert (await w.order("Paga 2.5 dólares a Arjun", amount="2.5")).kind == "approval"


async def test_con_la_variable_rige_el_tope_del_dia(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=250)
    first = await w.order("Paga 2 dólares a Arjun", amount=2)
    await approve(w, first, phrase="Acepto transferir 2.00 USDT a otras cuentas")
    second = await w.order("Paga 1 dólar a Arjun", amount=1)
    assert second.kind == "blocked" and "al día" in second.text


async def test_el_cambio_de_moneda_conserva_su_tope_aunque_la_transferencia_no_tenga(settings, clock, prices, tmp_path):
    from decimal import Decimal
    prices.bands["USDT/PERt"] = (Decimal("3.40"), Decimal("3.50"))
    w = await real_world(settings, clock, prices, tmp_path, cap=None, swap=True,
                         scope="account:read transactions:read swaps:execute transfers:read transfers:initiate")
    assert SWAP_CAP_MINOR == 100
    out = await w.c.orders.handle(w.sid, "Pasa 2 USDT a soles")
    assert out.kind == "blocked" and "máximo 1.00 USDT" in out.text


# ------------------------------------------------------------------ la aceptación escrita
async def approve(w: World, out, *, phrase: str | None, actor=None):
    actor = actor or WebActor(session_for(w.c, w.sid))
    return await w.c.decider.decide(w.sid, actor, out.approval_id, "approve", phrase)


async def test_la_tarjeta_trae_la_frase_exacta_solo_mientras_espera_el_ok(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1.5 dólares a Arjun", amount="1.5")
    card = Presenter(w.c).intent_json(out.intent_id)
    assert card["transfer_acceptance"] == "Acepto transferir 1.50 USDT a otras cuentas"
    await approve(w, out, phrase="Acepto transferir 1.50 USDT a otras cuentas")
    assert Presenter(w.c).intent_json(out.intent_id)["transfer_acceptance"] is None


@pytest.mark.parametrize("phrase", [None, "", "ok", "Acepto transferir 1.00 USDT a otras cuentas",
                                    "Acepto transferir 1.50 USD a otras cuentas", "Acepto transferir 1.50 USDT"])
async def test_sin_la_frase_correcta_no_se_mueve_nada(settings, clock, prices, tmp_path, phrase):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1.5 dólares a Arjun", amount="1.5")
    with pytest.raises(TransferAcceptanceRequired) as exc:
        await approve(w, out, phrase=phrase)
    assert exc.value.http_status == 422 and exc.value.code == "TRANSFER_ACCEPTANCE_REQUIRED"
    assert w.belo.count("belo_confirm_transfer") == 0 and w.rows("execution_starts") == []
    assert w.intent(out) == "pending_approval"


async def test_la_frase_correcta_se_acepta_sin_importar_mayusculas_ni_espacios(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1.5 dólares a Arjun", amount="1.5")
    await approve(w, out, phrase="  acepto   TRANSFERIR 1.50 usdt a otras  cuentas ")
    assert w.belo.count("belo_confirm_transfer") == 1


async def test_rechazar_no_pide_la_frase(settings, clock, prices, tmp_path):
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1.5 dólares a Arjun", amount="1.5")
    await w.c.decider.decide(w.sid, WebActor(session_for(w.c, w.sid)), out.approval_id, "reject")
    assert w.intent(out) == "rejected" and w.belo.count("belo_confirm_transfer") == 0


# ------------------------------------------------------------------ Telegram: se aprueba respondiendo la frase exacta
PHRASE = "Acepto transferir 1.50 USDT a otras cuentas"


async def telegram_world(settings, clock, prices, tmp_path):
    tg = fk.FakeTelegram()
    w = await real_world(settings, clock, prices, tmp_path, cap=None, tg=tg)
    await link_chat(w.c, w.sid, LUCIA_CHAT)
    w.llm.order = {"is_order": True, "destination": "Arjun", "amount": "1.5"}
    await send(w.c, LUCIA_CHAT, "Paga 1.5 dólares a Arjun")
    ask = next(m for m in reversed(tg.sent) if m["buttons"])           # el aviso de la aprobación, con sus botones
    return w, tg, ask


async def test_telegram_el_boton_aprobar_pide_la_frase_y_no_mueve_nada(settings, clock, prices, tmp_path):
    w, tg, ask = await telegram_world(settings, clock, prices, tmp_path)
    ap = ask["buttons"][0][1]
    await press(w.c, LUCIA_CHAT, ap)
    assert PHRASE in tg.last_to(LUCIA_CHAT)["text"] and "responde" in tg.last_to(LUCIA_CHAT)["text"]
    assert w.belo.count("belo_confirm_transfer") == 0 and w.rows("execution_starts") == []


async def test_telegram_responder_con_la_frase_exacta_aprueba_como_el_boton(settings, clock, prices, tmp_path):
    w, tg, ask = await telegram_world(settings, clock, prices, tmp_path)
    await send(w.c, LUCIA_CHAT, "  acepto TRANSFERIR 1.50 usdt a otras cuentas ", reply_to=ask["message_id"])
    assert w.belo.count("belo_confirm_transfer") == 1


@pytest.mark.parametrize("text", ["ok", "Acepto transferir 15.00 USDT a otras cuentas", "Acepto transferir 1.50 USD a otras cuentas"])
async def test_telegram_una_respuesta_que_no_coincide_no_mueve_nada_y_lo_dice(settings, clock, prices, tmp_path, text):
    w, tg, ask = await telegram_world(settings, clock, prices, tmp_path)
    await send(w.c, LUCIA_CHAT, text, reply_to=ask["message_id"])
    assert "no moví nada" in tg.last_to(LUCIA_CHAT)["text"] and PHRASE in tg.last_to(LUCIA_CHAT)["text"]
    assert w.belo.count("belo_confirm_transfer") == 0 and w.rows('execution_starts') == []


async def test_telegram_la_frase_suelta_no_aprueba(settings, clock, prices, tmp_path):
    w, tg, ask = await telegram_world(settings, clock, prices, tmp_path)
    await send(w.c, LUCIA_CHAT, PHRASE)
    assert "responde directamente" in tg.last_to(LUCIA_CHAT)["text"]
    assert w.belo.count("belo_confirm_transfer") == 0


async def test_la_aprobacion_de_otro_espacio_sigue_siendo_not_found(settings, clock, prices, tmp_path):
    from apoyo.domain.types import NotFound
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1.5 dólares a Arjun", amount="1.5")
    with pytest.raises(NotFound):
        await w.c.decider.decide("otro-espacio", WebActor("s"), out.approval_id, "approve", None)


async def test_la_orden_aun_pide_el_ok_del_plan_y_no_se_ejecuta_sola(settings, clock, prices, tmp_path):
    """El guardián sigue exigiendo el OK de la persona para una transferencia real (la confirmación por Telegram o web)."""
    w = await real_world(settings, clock, prices, tmp_path, cap=None)
    out = await w.order("Paga 1 dólar a Arjun")
    assert out.kind == "approval" and w.rows("execution_starts") == []
    verdict = w.c.ledger.latest_verdict(out.intent_id)
    assert verdict["outcome"] == "needs_approval"


def test_el_cuerpo_de_la_decision_acepta_la_frase_opcional():
    assert DecisionBody(decision="approve", acceptance="x").acceptance == "x"
    assert DecisionBody(decision="reject").acceptance is None
