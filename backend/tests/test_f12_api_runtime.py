"""F-12: webhook, invitaciones, arranque por modo (webhook y polling), transporte httpx, configuración y fronteras."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.config import ConfigError, Settings
from apoyo.llm.client import DeepSeekClient
from apoyo.telegram import BotApi, BotIdentity, TelegramApiError, TelegramRuntime

from . import telegram_fakes as fk
from .conftest import ORIGIN, Api
from .telegram_helpers import LUCIA_CHAT, STRANGER, UID, link_chat, make_tg, send

SECRET = "s3cr3t_ok"
HEADER = {"X-Telegram-Bot-Api-Secret-Token": SECRET}
TOKEN = "123456:FAKE-TOKEN-VALUE"


OPERATOR = {"X-Health-Token": "token-de-operador"}


def tg_settings(settings, mode="webhook", **kw) -> Settings:
    return replace(settings, health_token=OPERATOR["X-Health-Token"], telegram_mode=mode, telegram_bot_token=TOKEN, telegram_bot_username="belo_bot",
                   telegram_webhook_secret=SECRET, public_base_url="https://apoyo.example", **kw)


@pytest.fixture
def tg() -> fk.FakeTelegram:
    return fk.FakeTelegram()


@pytest.fixture
def web(settings, clock, prices, tg):
    app = create_app(tg_settings(settings), clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg,
                     verifier=fk.FakeVerifier())
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


# ------------------------------------------------------------------ webhook
def hook(client, update, headers=HEADER, **kw):
    return client.post("/api/telegram/webhook", json=update, headers=headers, **kw)


def test_webhook_sin_secreto_o_con_otro_es_404(web, tg):
    client, _ = web
    upd = fk.message(1, STRANGER, "hola")
    assert hook(client, upd, headers={}).status_code == 404
    assert hook(client, upd, headers={"X-Telegram-Bot-Api-Secret-Token": "otro"}).status_code == 404
    assert hook(client, upd, headers={"X-Telegram-Bot-Api-Secret-Token": SECRET + "x"}).status_code == 404
    assert hook(client, upd, headers={"X-Telegram-Bot-Api-Secret-Token": ""}).status_code == 404
    body = hook(client, upd, headers={}).json()
    assert body == {"error": {"code": "NOT_FOUND", "message": "No encontrado."}}
    assert tg.sent == []


def test_webhook_con_secreto_valido_entrega_al_bot_y_responde_ok(web, tg):
    client, _ = web
    r = hook(client, fk.message(10, STRANGER, "hola"))
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert tg.texts_to(STRANGER) == ["Este bot solo funciona con un link de invitación."]
    hook(client, fk.message(10, STRANGER, "hola"))  # reintento de Telegram: el mismo update
    assert len(tg.texts_to(STRANGER)) == 1


def test_webhook_no_pide_sesion_ni_csrf_ni_origin(web):
    client, _ = web
    assert hook(client, fk.message(11, STRANGER, "hola"), headers={**HEADER}).status_code == 200


def test_webhook_es_404_si_el_modo_no_es_webhook(settings, clock, prices, tg):
    app = create_app(tg_settings(settings, mode="polling"), clock=clock, prices=prices, llm=fk.FakeLLM(),
                     telegram_api=tg)
    with TestClient(app, base_url=ORIGIN) as client:
        assert hook(client, fk.message(1, STRANGER, "hola")).status_code == 404
    app = create_app(settings, clock=clock, prices=prices, llm=fk.FakeLLM())
    with TestClient(app, base_url=ORIGIN) as client:
        assert hook(client, fk.message(1, STRANGER, "hola")).status_code == 404


def test_webhook_rechaza_otros_metodos(web):
    client, _ = web
    assert client.get("/api/telegram/webhook", headers=HEADER).status_code == 405


def test_update_de_mas_de_16kb_con_secreto_valido_responde_200_sin_procesar(web, tg, caplog):
    client, c = web
    caplog.set_level(logging.WARNING, logger="apoyo.telegram")
    big = fk.message(20, STRANGER, "x" * 17_000)
    r = hook(client, big)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert tg.sent == [] and c.ledger.telegram.max_update_id() is None
    assert "telegram_update_too_large" in caplog.text


def test_update_grande_sin_content_length_chunked_tambien_se_descarta(web, tg, caplog):
    client, c = web
    caplog.set_level(logging.WARNING, logger="apoyo.telegram")

    def chunks():
        for _ in range(40):
            yield b" " * 1024

    r = client.post("/api/telegram/webhook", content=chunks(), headers={**HEADER, "Content-Type": "application/json"})
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert tg.sent == [] and "telegram_update_too_large" in caplog.text


def test_update_grande_con_secreto_invalido_sigue_siendo_404(web):
    client, _ = web
    assert hook(client, fk.message(21, STRANGER, "x" * 17_000), headers={}).status_code == 404


def test_json_invalido_con_secreto_valido_responde_200(web, tg):
    client, _ = web
    r = client.post("/api/telegram/webhook", content=b"{no es json", headers=HEADER)
    assert r.status_code == 200 and tg.sent == []


def test_el_tope_de_16kb_sigue_valiendo_en_api_v1(web):
    client, _ = web
    r = client.post("/api/v1/session", content=b"x" * 17_000, headers={"Origin": ORIGIN})
    assert r.status_code == 413


# ------------------------------------------------------------------ invitaciones
@pytest.fixture
def invited(settings, clock, prices, tg):
    app = create_app(tg_settings(settings, mode="polling"), clock=clock, prices=prices, llm=fk.FakeLLM(),
                     telegram_api=tg)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        yield api, app.state.container


def test_invitacion_de_la_duena(invited):
    api, c = invited
    r = api.post("/telegram/owner-invite")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["url"].startswith("https://t.me/belo_apoyo_bot?start=") and set(body) == {"url", "expires_at", "expires_local"}
    assert body["expires_at"].endswith("Z") and body["expires_local"][3] == " "
    token = body["url"].split("start=")[1]
    row = c.ledger._one("SELECT * FROM telegram_invites")
    assert row["role"] == "owner" and row["beneficiary_id"] is None and token not in row["token_hash"]
    assert len(token) <= 64  # el límite del parámetro start de Telegram


def test_invitacion_del_familiar(invited):
    api, c = invited
    state = api.get("/session").json()
    ben = c.ledger.beneficiaries(state["space_id"])[0]["id"]
    r = api.post(f"/beneficiaries/{ben}/telegram-invite")
    assert r.status_code == 200 and "start=" in r.json()["url"]
    row = c.ledger._one("SELECT * FROM telegram_invites")
    assert (row["role"], row["beneficiary_id"]) == ("beneficiary", ben)


def test_invitacion_de_un_beneficiario_ajeno_es_404(invited, settings):
    api, c = invited
    other = c.ledger.create_space(kind="demo", provider="simulated", persona_key="demo_default",
                                  timezone="America/Lima", ip_hash=None, now=c.clock())
    foreign = c.ledger.add_beneficiary(other, "Ajeno", "amigo", c.clock())
    r = api.post(f"/beneficiaries/{foreign}/telegram-invite")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert api.post("/beneficiaries/no-existe/telegram-invite").status_code == 404


def test_invitaciones_exigen_sesion_y_csrf(invited):
    api, _ = invited
    res = api.client.post("/api/v1/telegram/owner-invite", headers={"Origin": ORIGIN})
    assert res.status_code == 403 and res.json()["error"]["code"] == "CSRF_FAILED"
    api.client.cookies.clear()
    res = api.client.post("/api/v1/telegram/owner-invite", headers={"Origin": ORIGIN, "X-CSRF-Token": "x"})
    assert res.status_code == 401


def test_diez_invitaciones_por_hora_y_sesion(invited):
    api, _ = invited
    for _ in range(10):
        assert api.post("/telegram/owner-invite").status_code == 200
    r = api.post("/telegram/owner-invite")
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED" and "retry-after" in r.headers


def test_con_telegram_apagado_las_dos_rutas_responden_409(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices, llm=fk.FakeLLM())
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        state = api.login()
        ben = app.state.container.ledger.beneficiaries(state["space_id"])[0]["id"]
        for path in ("/telegram/owner-invite", f"/beneficiaries/{ben}/telegram-invite"):
            r = api.post(path)
            assert r.status_code == 409 and r.json()["error"]["code"] == "TELEGRAM_DISABLED"


def test_sin_usuario_del_bot_no_hay_link_que_emitir(settings, clock, prices, tg):
    s = replace(tg_settings(settings, mode="polling"), telegram_bot_username=None)
    tg.fail = {"get_me"}
    app = create_app(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        assert api.post("/telegram/owner-invite").status_code == 409


def test_mandate_y_health_exponen_el_borrador_el_modelo_y_el_estado_del_bot(invited):
    api, c = invited
    assert api.get("/mandate").json()["latest_draft"] is None
    assert api.client.get("/api/v1/health").json() == {"status": "ok"}
    health = api.client.get("/api/v1/health", headers=OPERATOR).json()
    assert health["llm_model"] == "deepseek-chat" and health["telegram"] in ("ok", "error")


# ------------------------------------------------------------------ arranque por modo
def runtime_of(c) -> TelegramRuntime:
    return c.telegram_runtime


async def test_arranque_en_polling_borra_el_webhook_y_toma_el_usuario_del_bot(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    tg.webhook = {"url": "x", "secret_token": "y"}
    await runtime_of(c).setup()
    assert tg.webhook is None and tg.calls[:2] == ["get_me", "delete_webhook"]
    assert c.invites.telegram_status("s").bot_username == "belo_apoyo_bot"
    assert runtime_of(c).status() == "ok"


async def test_si_getme_falla_queda_el_usuario_de_la_configuracion(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    tg.fail = {"get_me"}
    await runtime_of(c).setup()
    assert c.invites.telegram_status("s").bot_username == "belo_bot"


async def test_arranque_en_webhook_registra_url_y_secreto(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="webhook")
    assert runtime_of(c).status() == "error"  # hasta que setWebhook responde
    await runtime_of(c).setup()
    assert tg.webhook == {"url": "https://apoyo.example/api/telegram/webhook", "secret_token": "s3cr3t_ok"}
    assert "delete_webhook" not in tg.calls and runtime_of(c).status() == "ok"


async def test_si_set_webhook_falla_el_bot_queda_en_error_sin_tumbar_el_backend(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="webhook")
    tg.fail = {"set_webhook"}
    runtime_of(c).start()
    await asyncio.sleep(0.05)
    assert runtime_of(c).status() == "error"
    await runtime_of(c).stop()


async def test_polling_entrega_al_mismo_handle_update_y_avanza_el_offset(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    rt = runtime_of(c)
    tg.batches = [[fk.message(30, STRANGER, "uno"), fk.message(31, STRANGER, "dos")], [fk.message(32, STRANGER, "tres")]]
    assert await rt.poll_once(None) == 32
    assert await rt.poll_once(32) == 33
    assert tg.offsets == [None, 32]
    assert len(tg.texts_to(STRANGER)) == 3


async def test_polling_reanuda_desde_el_ultimo_update_procesado(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    await send(c, STRANGER, "hola")
    last = c.ledger.telegram.max_update_id()
    task = asyncio.create_task(runtime_of(c).poll_forever())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert tg.offsets[0] == last + 1


async def test_polling_reintenta_con_espera_exponencial_de_1_a_30_segundos(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    tg.fail = {"get_updates"}
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 8:
            raise asyncio.CancelledError

    rt = TelegramRuntime(c.settings, tg, c.telegram_updates, c.ledger, BotIdentity("x"), sleep=sleep)
    with pytest.raises(asyncio.CancelledError):
        await rt.poll_forever()
    assert waits == [1, 2, 4, 8, 16, 30, 30, 30] and rt.status() == "error"


async def test_el_bucle_de_polling_se_recupera_y_vuelve_a_ok(settings, clock, prices):
    c, tg, *_ = make_tg(settings, clock, prices, mode="polling")
    tg.fail = {"get_updates"}
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        tg.fail = set()

    rt = TelegramRuntime(c.settings, tg, c.telegram_updates, c.ledger, BotIdentity("x"), sleep=sleep)
    task = asyncio.create_task(rt.poll_forever())
    await asyncio.sleep(0.05)
    task.cancel()
    assert waits == [1] and rt.status() == "ok"


# ------------------------------------------------------------------ transporte httpx
def bot_api(handler) -> BotApi:
    return BotApi(TOKEN, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_send_message_con_botones_arma_el_teclado_en_linea():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"], seen["body"] = str(request.url), request.read()
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 55}})

    api = bot_api(handler)
    assert await api.send_message(7, "hola", [("Aprobar", "ap:x:a"), ("No enviar", "ap:x:r")]) == 55
    import json

    body = json.loads(seen["body"])
    assert seen["url"].endswith("/sendMessage") and body["chat_id"] == 7
    assert body["reply_markup"] == {"inline_keyboard": [[{"text": "Aprobar", "callback_data": "ap:x:a"},
                                                         {"text": "No enviar", "callback_data": "ap:x:r"}]]}


async def test_los_errores_del_transporte_no_llevan_el_token(caplog):
    caplog.set_level(logging.DEBUG)

    def refused(request):
        raise httpx.ConnectError(f"no conecta a {request.url}")

    def api_error(request):
        return httpx.Response(401, json={"ok": False, "description": f"bad {request.url}"})

    def not_json(request):
        return httpx.Response(200, content=b"<html>")

    for handler in (refused, api_error, not_json):
        with pytest.raises(TelegramApiError) as err:
            await bot_api(handler).send_message(1, "x")
        assert TOKEN not in str(err.value) and TOKEN not in repr(err.value) and err.value.__cause__ is None
    assert TOKEN not in caplog.text
    assert logging.getLogger("httpx").level >= logging.WARNING


async def test_get_updates_pide_offset_timeout_y_tipos_permitidos():
    import json

    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.read())
        return httpx.Response(200, json={"ok": True, "result": [{"update_id": 5}]})

    assert await bot_api(handler).get_updates(5, 25) == [{"update_id": 5}]
    assert seen["body"] == {"timeout": 25, "allowed_updates": ["message", "callback_query"], "offset": 5}


async def test_set_webhook_envia_url_secreto_y_tipos_permitidos():
    import json

    seen = {}

    def handler(request):
        seen["url"], seen["body"] = str(request.url), json.loads(request.read())
        return httpx.Response(200, json={"ok": True, "result": True})

    await bot_api(handler).set_webhook("https://x/api/telegram/webhook", "sec")
    assert seen["url"].endswith("/setWebhook")
    assert seen["body"] == {"url": "https://x/api/telegram/webhook", "secret_token": "sec",
                            "allowed_updates": ["message", "callback_query"]}


async def test_edit_y_delete_y_answer_llaman_a_su_metodo():
    paths = []

    def handler(request):
        paths.append(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 9} if "edit" in paths[-1] else True})

    api = bot_api(handler)
    assert await api.edit_message(1, 9, "t") == 9
    await api.delete_message(1, 9)
    await api.answer_callback("cb", "t")
    assert paths == ["editMessageText", "deleteMessage", "answerCallbackQuery"]


# ------------------------------------------------------------------ configuración
def test_config_error_si_faltan_los_requisitos_del_modo(settings):
    ok = tg_settings(settings)
    ok.validate_for_startup()
    for bad in (replace(ok, telegram_bot_token=""), replace(ok, telegram_mode="polling", telegram_bot_token=" "),
                replace(ok, telegram_webhook_secret=""), replace(ok, telegram_webhook_secret="con espacio"),
                replace(ok, telegram_webhook_secret="x" * 257), replace(ok, public_base_url="http://x.example"),
                replace(ok, public_base_url=""), replace(ok, telegram_mode="otro")):
        with pytest.raises(ConfigError):
            bad.validate_for_startup()
    replace(ok, telegram_mode="polling", telegram_webhook_secret="", public_base_url="").validate_for_startup()
    replace(settings, telegram_mode="off").validate_for_startup()


def test_create_app_no_arranca_con_la_configuracion_incompleta(settings, clock, prices):
    with pytest.raises(ConfigError):
        create_app(replace(settings, telegram_mode="webhook", telegram_bot_token=TOKEN), clock=clock, prices=prices)


def test_el_token_y_el_secreto_no_salen_en_repr(settings):
    assert TOKEN not in repr(tg_settings(settings)) and SECRET not in repr(tg_settings(settings))


def test_from_env_lee_telegram_y_el_modelo(monkeypatch, tmp_path):
    for k, v in {"APP_ENV": "dev", "APOYO_DATA_DIR": str(tmp_path), "TELEGRAM_MODE": "webhook",
                 "TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_WEBHOOK_SECRET": SECRET, "TELEGRAM_BOT_USERNAME": "@Mi_Bot",
                 "PUBLIC_BASE_URL": "https://apoyo.example/", "LLM_MODEL": "deepseek-reasoner",
                 "LLM_BASE_URL": "https://llm.example"}.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    assert (s.telegram_mode, s.telegram_bot_username, s.public_base_url) == ("webhook", "Mi_Bot", "https://apoyo.example")
    assert (s.llm_model, s.llm_base_url) == ("deepseek-reasoner", "https://llm.example")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_por_defecto_telegram_esta_apagado_y_el_modelo_es_deepseek_chat(monkeypatch, tmp_path):
    for k in ("TELEGRAM_MODE", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("APOYO_DATA_DIR", str(tmp_path))
    s = Settings.from_env()
    assert (s.telegram_mode, s.llm_model) == ("off", "deepseek-chat")


# ------------------------------------------------------------------ modelo
async def test_el_cliente_registra_el_modelo_que_respondio(settings, caplog):
    from pydantic import BaseModel

    class Out(BaseModel):
        x: int = 1

    async def create(**kw):
        assert kw["model"] == "deepseek-chat"
        return SimpleNamespace(model="deepseek-flash", choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    client = DeepSeekClient(settings, "k", openai_client=fake)
    assert client.served_model is None
    caplog.set_level(logging.INFO, logger="apoyo.llm")
    res = await client.complete_json(purpose="draft_mandate", space_id=None, system="s", user="u", schema=Out,
                                     timeout_s=2)
    assert res.ok and client.served_model == "deepseek-flash"
    assert "requested_model=deepseek-chat served_model=deepseek-flash" in caplog.text


def test_health_muestra_el_modelo_que_respondio(settings, clock, prices):
    llm = fk.FakeLLM()
    llm.served_model = "deepseek-flash"
    app = create_app(replace(settings, health_token=OPERATOR["X-Health-Token"]), clock=clock, prices=prices, llm=llm)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/health", headers=OPERATOR).json()["llm_model"] == "deepseek-flash"


# ------------------------------------------------------------------ pentest 2026-11-28 · B-4 (tope de invitaciones)
def test_un_espacio_demo_tiene_un_tope_de_invitaciones_de_telegram(settings, clock, prices, tg):
    app = create_app(replace(tg_settings(settings, mode="polling"), telegram_invites_per_demo_space=3),
                     clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        assert [api.post("/telegram/owner-invite").status_code for _ in range(3)] == [200, 200, 200]
        r = api.post("/telegram/owner-invite")
        assert r.status_code == 429 and r.json()["error"]["code"] == "INVITE_LIMIT"
        other = Api(client)
        other.login()                                                   # otro espacio: su propio tope
        assert other.post("/telegram/owner-invite").status_code == 200


def test_con_el_tope_agotado_registrar_una_cuenta_sigue_pero_sin_link(settings, clock, prices, tg):
    app = create_app(replace(tg_settings(settings, mode="polling"), telegram_invites_per_demo_space=0),
                     clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg)
    with TestClient(app, base_url=ORIGIN) as client:
        api = Api(client)
        api.login()
        r = api.post("/destinations", {"kind": "phone", "address": "+5491155550000", "label": "Cuenta nueva",
                                       "beneficiary_id": app.state.container.ledger.beneficiaries(
                                           api.get("/session").json()["space_id"])[0]["id"],
                                       "secret_word": "Mandarina", "secret_shared_by_call": True})
        assert r.status_code == 200, r.text
        assert r.json()["invite"] is None
