"""Una sola verdad sobre belo: el onboarding («Tus primeros pasos») y Configuración leen el mismo hecho, que es que exista el
vínculo de lectura del espacio. Omitir el paso o que el servidor no tenga belo NO es estar conectado, y el estado lo dice."""

from __future__ import annotations

import pytest

from apoyo.belo import mcp_normalize as norm
from apoyo.belo.mcp_link import ToolFailure

from .test_belo_link import belo_settings, connected, oauth, owner, web as belo_web  # noqa: F401  (fixtures compartidas)
from .test_f32_onboarding import ident, new_owner, put, web as plain_web  # noqa: F401  (servidor sin belo)

SELF = {"id": "c0", "name": "Yo", "tier": "self", "addresses": [{"addressType": "BELOTAG", "address": "lucia.pe"}]}
OTHER = {"id": "c2", "name": "Ana", "tier": "favorite", "addresses": [{"addressType": "BELOTAG", "address": "anaperez"}]}


class Mcp:
    def __init__(self, contacts):
        self.contacts, self.calls = contacts, []

    async def call_tools(self, access_token, calls):
        out = []
        for name, args in calls:
            self.calls.append((name, args))
            if name == "belo_get_balances":
                out.append([{"currency": "USDT", "available": "1"}])
            elif name == "belo_list_contacts":
                out.append(self.contacts)
            else:
                out.append({"transactions": []} if name == "belo_list_transactions" else {"vaults": []})
        return out


@pytest.fixture
def reader():
    return Mcp({"contacts": [OTHER, SELF]})


def identities(container) -> int:
    return container.belo_link.store.conn.execute("SELECT count(*) AS n FROM belo_identity").fetchone()["n"]


# ------------------------------------------------------------------------------------------ estado del paso de belo
def test_servidor_sin_belo_el_paso_no_bloquea_pero_no_dice_conectado(plain_web):
    client, _ = plain_web
    v = new_owner(client).get("/onboarding").json()
    assert (v["belo_connected"], v["belo_state"]) == (False, "unavailable")
    assert v["steps"][0] == {"key": "belo", "done": True}                      # no bloquea el resto, pero tampoco miente


def test_omitir_deja_estado_omitido_y_avanza(belo_web):
    client, _ = belo_web
    api = new_owner(client)
    assert put(api, 0).json()["belo_state"] == "pending"
    v = put(api, 1, belo_skipped=True).json()
    assert (v["belo_connected"], v["belo_state"], v["next_step"]) == (False, "skipped", "income_goal")
    assert v["steps"][0]["done"] is True


def test_conectado_gana_sobre_omitido_y_al_desconectar_vuelve_a_omitido(belo_web):
    client, _ = belo_web
    api = connected(client)
    put(api, 0, belo_skipped=True)
    assert api.get("/onboarding").json()["belo_state"] == "connected"
    assert api.post("/belo/disconnect", {}).status_code == 200
    v = api.get("/onboarding").json()
    assert (v["belo_connected"], v["belo_state"]) == (False, "skipped")


def test_conectado_y_luego_desconectado_vuelve_a_pendiente_en_onboarding_y_en_state(belo_web):
    client, _ = belo_web
    api = connected(client)
    v = api.get("/onboarding").json()
    assert (v["belo_state"], v["steps"][0]["done"]) == ("connected", True)
    api.post("/belo/disconnect", {})
    v = api.get("/onboarding").json()
    assert (v["belo_state"], v["steps"][0]["done"], v["next_step"]) == ("pending", False, "intro")
    assert api.get("/state").json()["onboarding"]["steps_done"] == 0


# ------------------------------------------------------------------------------------------ /belo/account
def test_account_sin_belo_en_el_servidor_es_no_disponible(plain_web):
    client, _ = plain_web
    assert new_owner(client).get("/belo/account").json() == {"status": "unavailable", "email": None, "belotag": None}


def test_account_sin_vinculo(belo_web):
    client, _ = belo_web
    assert owner(client).get("/belo/account").json() == {"status": "not_connected", "email": None, "belotag": None}


def test_account_conectado_trae_el_belotag_propio_y_no_el_de_un_contacto(belo_web, reader):
    client, _ = belo_web
    api = connected(client)
    assert api.get("/belo/account").json() == {"status": "ok", "email": None, "belotag": "lucia.pe"}
    assert ("belo_list_contacts", {"addressType": "BELOTAG"}) in reader.calls


def test_account_guarda_el_belotag_junto_al_vinculo_y_se_va_con_el(belo_web, reader):
    client, container = belo_web
    api = connected(client)
    api.get("/belo/account")
    assert identities(container) == 1
    before = len(reader.calls)
    assert api.get("/belo/account").json()["belotag"] == "lucia.pe"
    assert len(reader.calls) == before                                          # ya guardado: no se vuelve a pedir
    api.post("/belo/disconnect", {})
    assert identities(container) == 0
    assert api.get("/belo/account").json()["status"] == "not_connected"


def test_account_sin_belotag_en_la_libreta_muestra_conectado_sin_inventar(belo_web, reader):
    client, container = belo_web
    reader.contacts = {"contacts": [OTHER]}
    api = connected(client)
    assert api.get("/belo/account").json() == {"status": "ok", "email": None, "belotag": None}
    assert identities(container) == 0


def test_account_con_la_herramienta_caida_sigue_conectado(belo_web, reader):
    client, _ = belo_web
    reader.contacts = ToolFailure()
    api = connected(client)
    assert api.get("/belo/account").json() == {"status": "ok", "email": None, "belotag": None}


def test_account_no_escribe_el_belotag_en_el_log(belo_web, caplog):
    client, _ = belo_web
    api = connected(client)
    with caplog.at_level("DEBUG"):
        api.get("/belo/account")
    assert "lucia.pe" not in caplog.text


# ------------------------------------------------------------------------------------------ normalizador
def test_own_belotag_solo_del_contacto_self_y_tipo_belotag():
    assert norm.own_belotag({"contacts": [OTHER, SELF]}) == "lucia.pe"
    assert norm.own_belotag({"contacts": [OTHER]}) is None
    assert norm.own_belotag({"contacts": [{**SELF, "addresses": [{"addressType": "PIX", "address": "x"}]}]}) is None
    assert norm.own_belotag({"contacts": [{**SELF, "addresses": [{"addressType": "BELOTAG", "address": "a b<script>"}]}]}) is None
    assert norm.own_belotag("raro") is None
