"""La API de movimientos reales (`/api/v1/vault-moves`) con el registro principal real y el escritor falso.

I19 (demo y otros espacios = 404), I4 (cuerpos con campos de más = 422), I3 por HTTP, la fuente real (el ahorro del corte en
modo propuesta) y el recorrido de la persona de punta a punta. Nada toca la red."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.belo.real import ProposalStore
from apoyo.belo_write.fake import FakeVaultWriter
from apoyo.belo_write.port import VaultInfo
from apoyo.belo_write.tools import schema_sha256
from apoyo.domain import iso
from apoyo.domain.sqlite_lock import LockedConnection
from apoyo.vault_moves.link import import_write_link
from apoyo.belo_write.cipher import WriteTokenCipher

from .conftest import ORIGIN, Api
from .test_f17_auth import FakeIdentity, as_api, login, tok
from .vault_helpers import FakeBalances, WRITE_KEY, YieldingWriter
from .helpers import lucia_rules

CODE = "482913"
TOOLS = ('{"tools": {"list_vaults": {"name": "vl", "schema_sha256": "%s"}, "initiate": {"name": "vd", "schema_sha256": "%s", '
         '"args": {"vault_ref": "v", "amount": "a"}}, "confirm": {"name": "vc", "schema_sha256": "%s", "args": '
         '{"operation_ref": "o", "code": "c"}}, "status": {"name": "vs", "schema_sha256": "%s", "args": '
         '{"operation_ref": "o"}}}}') % ((schema_sha256({}),) * 4)


@pytest.fixture
def vm_settings(settings, tmp_path):
    return replace(settings, vault_moves_enabled=True, vault_moves_space_id="aun-no-se", belo_write_token_key=WRITE_KEY,
                   belo_moves_db_path=str(tmp_path / "belo_moves.sqlite"), belo_write_tools=TOOLS,
                   vault_first_time_cap_minor=100, vault_per_move_cap_minor=500, vault_daily_cap_minor=1_000,
                   vault_monthly_cap_minor=3_000)


class Rig:
    def __init__(self, client: TestClient, container, writer: FakeVaultWriter, balances: FakeBalances) -> None:
        self.client, self.c, self.writer, self.balances = client, container, writer, balances
        self.api: Api | None = None
        raw = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        raw.row_factory = sqlite3.Row
        self.proposals = ProposalStore(LockedConnection(raw))
        self.c.ledger.status_overlay = self.proposals.overlay

    def login_owner(self, enable: bool = True) -> Api:
        self.api = as_api(self.client, login(self.client, tok()).json())
        space_id = self.client.get("/api/v1/session").json()["space_id"]
        if enable:
            vm = self.c.vault_moves
            vm.cfg = replace(vm.cfg, space_id=space_id)
            import_write_link(vm.store, WriteTokenCipher(WRITE_KEY), space_id,
                              {"access_token": "tok-escritura", "expires_in": 3600, "scope": "vaults:read vaults:write"},
                              self.c.clock())
        self.space_id = space_id
        return self.api

    def savings(self, amount_minor: int = 6_000, as_proposal: bool = True, valid_for: timedelta = timedelta(days=3)) -> str:
        """El ahorro de un corte (en modo propuesta, como el de una cuenta con belo real), creado DESPUÉS del vínculo."""
        c, now, sid = self.c, self.c.clock() + timedelta(minutes=5), self.space_id
        mandate_id, _ = c.ledger.add_mandate(space_id=sid, rules=lucia_rules(), source="preset", session_id=None, now=now)
        cut = c.ledger.insert_cut_run(space_id=sid, scheduled_for=now + timedelta(seconds=len(self.__dict__)), trigger="schedule",
                                      demo_request_id=None, mandate_version_id=mandate_id, outcome="planned",
                                      base_minor=200_000, business_month="2026-11", error_code=None, started_at=now,
                                      recorded_at=now)
        plan = c.ledger.insert_plan(space_id=sid, cut_run_id=cut, mandate_version_id=mandate_id, base_minor=200_000,
                                    buffer_reserved=0, options=[], chosen_key="as_mandated", chosen_by="single_option",
                                    reason_code="AS_MANDATED", trim_reason=None, llm_outcome=None, llm_error_type=None,
                                    now=now)
        intent = c.ledger.insert_intent(
            space_id=sid, plan_id=plan, mandate_version_id=mandate_id, kind="savings_conversion",
            destination_id=None, amount_minor=amount_minor, currency="USD", pay_amount_minor=amount_minor,
            pay_currency="USDT", purpose=None, business_month="2026-11", idempotency_key=f"{plan}:savings",
            created_at=iso(now))
        if as_proposal:
            self.proposals.add_cut(sid, cut, [(intent, now + valid_for)], now)
        return intent

    def pin(self):
        r = self.api.post("/vault-moves/vaults/pin", {"vault_ref": "vault-1"})
        assert r.status_code == 200, r.text


@pytest.fixture
def rig(vm_settings, clock, prices):
    writer, balances = YieldingWriter(vaults=[VaultInfo("vault-1", "Viaje", "USDT", 500)]), FakeBalances(10_000)
    app = create_app(vm_settings, clock=clock, prices=prices, id_verifier=FakeIdentity(), vault_writer=writer,
                     vault_balances=balances)
    with TestClient(app, base_url=ORIGIN) as client:
        yield Rig(client, app.state.container, writer, balances)


# ============================================================================================ recorrido completo
def test_recorrido_de_punta_a_punta_con_el_ahorro_del_corte_como_fuente(rig, clock):
    api = rig.login_owner()
    intent = rig.savings(6_000)
    rig.pin()
    overview = api.get("/vault-moves").json()
    assert overview["link_present"] and overview["paused"] is False
    assert overview["sources"] == [{"intent_id": intent, "source_amount_minor": 6_000, "amount_minor": 100,
                                    "currency": "USDT", "first_time": True, "move_id": None}]

    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    assert (proposal["status"], proposal["amount_minor"], proposal["source_amount_minor"]) == ("proposed", 100, 6_000)

    decided = api.post(f"/vault-moves/{proposal['id']}/decision",
                       {"decision": "approve", "proposal_sha256": proposal["proposal_sha256"]})
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "awaiting_code" and decided.json()["second_factor"] == "code_in_elo"

    coded = api.post(f"/vault-moves/{proposal['id']}/code", {"code": CODE})
    assert coded.status_code == 200 and coded.json()["status"] == "settling"
    rig.writer.status = "success"
    final = api.get(f"/vault-moves/{proposal['id']}").json()
    assert final["status"] == "reconciled"
    assert api.get("/vault-moves").json()["moves"][0]["id"] == proposal["id"]
    assert rig.c.ledger.status_of(intent, clock()) == "proposed"           # la propuesta del corte no se toca


# ============================================================================================ I19
@pytest.mark.parametrize("method,path,body", [
    ("get", "/vault-moves", None), ("get", "/vault-moves/vaults", None), ("get", "/vault-moves/abc", None),
    ("post", "/vault-moves/vaults/pin", {"vault_ref": "vault-1"}), ("post", "/vault-moves", {"source_intent_id": "x"}),
    ("post", "/vault-moves/abc/decision", {"decision": "approve", "proposal_sha256": "0" * 64}),
    ("post", "/vault-moves/abc/code", {"code": CODE}),
])
def test_i19_la_demo_recibe_404_en_todos_los_endpoints(rig, method, path, body):
    demo = Api(rig.client)
    demo.login()
    r = demo.get(path) if method == "get" else demo.post(path, body)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND", r.text
    assert rig.writer.list_calls == 0 and rig.writer.initiate_calls == []


@pytest.mark.parametrize("method,path,body", [
    ("get", "/vault-moves", None), ("get", "/vault-moves/vaults", None), ("get", "/vault-moves/abc", None),
    ("post", "/vault-moves/vaults/pin", {"vault_ref": "vault-1"}), ("post", "/vault-moves", {"source_intent_id": "x"}),
    ("post", "/vault-moves/abc/decision", {"decision": "approve", "proposal_sha256": "0" * 64}),
    ("post", "/vault-moves/abc/code", {"code": CODE}),
])
def test_i19_un_owner_que_no_es_el_habilitado_recibe_404(rig, method, path, body):
    api = rig.login_owner(enable=False)                                  # el servicio habilita otro espacio
    r = api.get(path) if method == "get" else api.post(path, body)
    assert r.status_code == 404, r.text
    assert rig.writer.list_calls == 0 and rig.writer.initiate_calls == []


def test_i19_con_el_flag_apagado_la_ruta_no_existe_para_nadie(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices, id_verifier=FakeIdentity())
    assert app.state.container.vault_moves is None
    with TestClient(app, base_url=ORIGIN) as client:
        api = as_api(client, login(client, tok()).json())
        assert api.get("/vault-moves").status_code == 404 and api.post("/vault-moves", {"source_intent_id": "x"}).status_code == 404


def test_sin_sesion_no_hay_acceso(rig):
    assert rig.client.get("/api/v1/vault-moves").status_code == 401
    assert rig.client.post("/api/v1/vault-moves", json={"source_intent_id": "x"}, headers={"Origin": ORIGIN}).status_code in (401, 403)


def test_un_post_sin_csrf_o_con_otro_origen_se_rechaza(rig):
    api = rig.login_owner()
    for headers in ({"Origin": ORIGIN}, {"Origin": "http://evil.example", "X-CSRF-Token": api.csrf},
                    {"X-CSRF-Token": api.csrf}):
        r = rig.client.post("/api/v1/vault-moves/vaults/pin", json={"vault_ref": "vault-1"}, headers=headers)
        assert r.status_code == 403, headers
    assert rig.writer.initiate_calls == []


# ============================================================================================ I4
def test_i4_un_cuerpo_con_monto_o_alcancia_de_mas_es_422_y_no_llama_a_belo(rig):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    sha = proposal["proposal_sha256"]
    for extra in ({"amount": 5000}, {"amount_minor": 500}, {"vault_ref": "otra"}, {"currency": "USDC"}):
        r = api.post(f"/vault-moves/{proposal['id']}/decision", {"decision": "approve", "proposal_sha256": sha, **extra})
        assert r.status_code == 422, extra
    assert api.post("/vault-moves", {"source_intent_id": intent, "amount_minor": 500}).status_code == 422
    assert rig.writer.initiate_calls == [] and api.get(f"/vault-moves/{proposal['id']}").json()["status"] == "proposed"


def test_i4_aprobar_con_el_hash_de_otra_propuesta_es_409(rig):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    r = api.post(f"/vault-moves/{proposal['id']}/decision", {"decision": "approve", "proposal_sha256": "a" * 64})
    assert r.status_code == 409 and r.json()["error"]["code"] == "PROPOSAL_CHANGED" and rig.writer.initiate_calls == []
    r = api.post(f"/vault-moves/{proposal['id']}/decision", {"decision": "approve", "proposal_sha256": "no-es-hash"})
    assert r.status_code == 422


# ============================================================================================ I3 por HTTP
def test_i3_un_segundo_clic_recibe_409_y_no_duplica(rig):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    body = {"decision": "approve", "proposal_sha256": proposal["proposal_sha256"]}
    first, second = api.post(f"/vault-moves/{proposal['id']}/decision", body), \
        api.post(f"/vault-moves/{proposal['id']}/decision", body)
    assert (first.status_code, second.status_code) == (200, 409)
    assert second.json()["error"]["code"] == "ALREADY_DECIDED" and len(rig.writer.initiate_calls) == 1


# ============================================================================================ I14 / I9 por HTTP
def test_i14_proponer_dos_veces_la_misma_fuente_es_409(rig):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    assert api.post("/vault-moves", {"source_intent_id": intent}).status_code == 200
    again = api.post("/vault-moves", {"source_intent_id": intent})
    assert again.status_code == 409 and again.json()["error"]["code"] == "SOURCE_ALREADY_MOVED"


@pytest.mark.parametrize("bad", ["12; DROP", "1" * 64, "123", "abcdef", "12 34 56", " 482913", "482913\n"])
def test_i9_un_codigo_de_forma_invalida_es_422_sin_llamar_a_belo(rig, bad):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    api.post(f"/vault-moves/{proposal['id']}/decision", {"decision": "approve", "proposal_sha256": proposal["proposal_sha256"]})
    r = api.post(f"/vault-moves/{proposal['id']}/code", {"code": bad})
    assert r.status_code == 422 and rig.writer.confirm_calls == 0
    assert bad not in r.text or bad.strip() == ""                       # el 422 no devuelve lo que se envió


def test_i9_el_codigo_no_aparece_en_ninguna_respuesta_ni_en_la_base(rig, tmp_path):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    api.post(f"/vault-moves/{proposal['id']}/decision", {"decision": "approve", "proposal_sha256": proposal["proposal_sha256"]})
    r = api.post(f"/vault-moves/{proposal['id']}/code", {"code": CODE})
    assert CODE not in r.text and CODE not in api.get(f"/vault-moves/{proposal['id']}").text
    rig.c.vault_moves.store.conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    blobs = b"".join(p.read_bytes() for p in tmp_path.glob("belo_moves.sqlite*")) + \
        b"".join(p.read_bytes() for p in tmp_path.glob("apoyo.sqlite*"))
    assert CODE.encode() not in blobs and b"tok-escritura" not in blobs


# ============================================================================================ la fuente es el ahorro del corte
def test_un_ahorro_vencido_o_descartado_no_sirve_de_fuente(rig, clock):
    api = rig.login_owner()
    intent = rig.savings(valid_for=-timedelta(minutes=10))             # la propuesta del corte venció con su mes
    rig.pin()
    r = api.post("/vault-moves", {"source_intent_id": intent})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SOURCE_NOT_EXECUTED_SAVINGS"


def test_un_ahorro_sin_proponer_ni_ejecutar_no_sirve_de_fuente(rig):
    api = rig.login_owner()
    intent = rig.savings(as_proposal=False)                             # `queued` en el registro: nadie lo confirmó
    rig.pin()
    r = api.post("/vault-moves", {"source_intent_id": intent})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SOURCE_NOT_EXECUTED_SAVINGS"


def test_el_intent_de_otro_espacio_no_sirve_de_fuente(rig):
    api = rig.login_owner()
    rig.pin()
    other = Api(rig.client)
    r = api.post("/vault-moves", {"source_intent_id": "intent-de-otro"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SOURCE_NOT_EXECUTED_SAVINGS" and other is not None


# ============================================================================================ lectura de alcancías
def test_listar_y_fijar_solo_alcancias_en_usdt_o_usdc(rig):
    api = rig.login_owner()
    rig.writer.vaults = [VaultInfo("vault-1", "Viaje", "USDT", 500), VaultInfo("v-ars", "Pesos", "ARS", 0)]
    assert [v["vault_ref"] for v in api.get("/vault-moves/vaults").json()["vaults"]] == ["vault-1"]
    assert api.post("/vault-moves/vaults/pin", {"vault_ref": "v-ars"}).status_code == 409
    assert api.post("/vault-moves/vaults/pin", {"vault_ref": "no-existe"}).status_code == 409
    pinned = api.post("/vault-moves/vaults/pin", {"vault_ref": "vault-1"}).json()["vaults"]
    assert pinned[0]["pinned"] is True


def test_si_belo_no_responde_la_lista_de_alcancias_es_502_sin_detalle(rig):
    api = rig.login_owner()
    rig.writer.fail_list = True
    r = api.get("/vault-moves/vaults")
    assert r.status_code == 502 and "belo no responde" not in r.text


def test_el_kill_switch_se_ve_como_409_y_no_se_llama(rig):
    api = rig.login_owner()
    intent = rig.savings()
    rig.pin()
    proposal = api.post("/vault-moves", {"source_intent_id": intent}).json()
    open(rig.c.settings.kill_switch_file, "w").write("1")
    r = api.post(f"/vault-moves/{proposal['id']}/decision",
                 {"decision": "approve", "proposal_sha256": proposal["proposal_sha256"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "GLOBAL_KILL_SWITCH"
    assert rig.writer.initiate_calls == []
    assert api.get(f"/vault-moves/{proposal['id']}").json()["status"] == "blocked"
