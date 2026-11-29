"""POST /api/v1/telegram/disconnect: desvincula el chat de la dueña de SU espacio, sin tocar el de nadie más y sin
borrar historia (el registro es append-only)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app

from . import telegram_fakes as fk
from .conftest import ORIGIN, Api
from .telegram_helpers import link_chat
from .test_f17_auth import FakeIdentity, as_api, login, tok


@pytest.fixture
def world(settings, clock, prices):
    s = replace(settings, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot")
    app = create_app(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=fk.FakeTelegram(),
                     id_verifier=FakeIdentity())
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


def owner(client, uid):
    client.cookies.clear()
    body = login(client, tok(uid=uid, email=f"{uid}@example.com")).json()
    return as_api(client, body), body["space_id"]


def linked(api) -> bool:
    return api.get("/state").json()["telegram"]["owner_linked"]


async def test_desconectar_deja_el_espacio_sin_vinculo_y_permite_volver_a_conectar(world):
    client, c = world
    api, space = owner(client, "uid-a")
    await link_chat(c, space, 7001)
    assert linked(api)
    r = api.post("/telegram/disconnect")
    assert r.status_code == 200 and r.json() == {"connected": False}
    assert not linked(api) and c.ledger.telegram.owner_link(space) is None
    assert c.ledger.telegram.links_for_chat(7001) == []     # ese chat ya no es de nadie
    await link_chat(c, space, 7002)                          # se puede conectar de nuevo
    assert linked(api) and c.ledger.telegram.owner_link(space)["chat_id"] == 7002


async def test_desconectar_es_idempotente_y_no_toca_el_historial(world):
    client, c = world
    api, space = owner(client, "uid-a")
    await link_chat(c, space, 7001)
    before = c.ledger._one("SELECT COUNT(*) n FROM notifications")["n"]
    assert api.post("/telegram/disconnect").status_code == 200
    assert api.post("/telegram/disconnect").status_code == 200
    assert c.ledger._one("SELECT COUNT(*) n FROM notifications")["n"] == before
    assert c.ledger._one("SELECT COUNT(*) n FROM telegram_links WHERE chat_id=7001")["n"] == 1   # nada se borró
    assert c.ledger._one("SELECT COUNT(*) n FROM telegram_links WHERE space_id=? AND chat_id=0", space)["n"] == 1


async def test_el_chat_desconectado_ya_no_puede_aprobar(world):
    client, c = world
    api, space = owner(client, "uid-a")
    await link_chat(c, space, 7001)
    link_id = c.ledger.telegram.owner_link(space)["id"]
    assert c.ledger.telegram.is_current_owner_link(space, link_id)
    api.post("/telegram/disconnect")
    assert not c.ledger.telegram.is_current_owner_link(space, link_id)


async def test_aislamiento_entre_espacios(world):
    client, c = world
    api_a, space_a = owner(client, "uid-a")
    await link_chat(c, space_a, 7001)
    api_b, space_b = owner(client, "uid-b")
    await link_chat(c, space_b, 7002)
    assert api_b.post("/telegram/disconnect").status_code == 200
    assert not linked(api_b)
    assert c.ledger.telegram.owner_link(space_a)["chat_id"] == 7001     # el vínculo de A sigue
    api_a, _ = owner(client, "uid-a")
    assert linked(api_a)


async def test_el_vinculo_de_un_familiar_no_se_toca(world):
    client, c = world
    api, space = owner(client, "uid-a")
    ben = api.post("/beneficiaries", {"display_name": "Graciela", "relationship": "mamá"}).json()["id"]
    await link_chat(c, space, 7001)
    await link_chat(c, space, 7003, role="beneficiary", beneficiary_id=ben)
    api.post("/telegram/disconnect")
    assert c.ledger.telegram.beneficiary_link(space, ben)["chat_id"] == 7003


def test_la_demo_recibe_403(world):
    client, _ = world
    client.cookies.clear()
    api = Api(client)
    api.login()
    r = api.post("/telegram/disconnect")
    assert r.status_code == 403 and r.json()["error"]["code"] == "DEMO_NOT_DISCONNECTABLE"


def test_exige_sesion_origin_y_csrf(world):
    client, _ = world
    api, _ = owner(client, "uid-a")
    url = "/api/v1/telegram/disconnect"
    assert client.post(url, headers={"Origin": ORIGIN}).status_code == 403                       # sin CSRF
    assert client.post(url, headers={"Origin": "https://evil.example", "X-CSRF-Token": api.csrf}).status_code == 403
    client.cookies.clear()
    assert client.post(url, headers={"Origin": ORIGIN, "X-CSRF-Token": "x"}).status_code == 401
