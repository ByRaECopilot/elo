"""Las 8 herramientas de lectura del MCP de belo: rendimiento real, contactos, direcciones de depósito y detalle de un
movimiento. El MCP va simulado; ninguna prueba toca la red. Solo cuentas owner con vínculo, siempre en solo lectura."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from cryptography.fernet import Fernet

from apoyo.api.presenter import Presenter
from apoyo.belo import mcp_normalize as norm
from apoyo.belo.mcp_link import READ_TOOLS, SCOPE, TOOL_SCOPES, ToolFailure, _decode, _looks_denied
from apoyo.domain import business_month, iso

from .conftest import Api
from .helpers import make, new_space
from .test_belo_link import belo_settings, connected, oauth, owner, web  # noqa: F401  (fixtures compartidas)

OLD_SCOPE = "account:read transactions:read vaults:read offline_access"
KEY = Fernet.generate_key().decode()

BALANCES = [{"currency": "USDT", "available": "10.5"}]
VAULTS = {"vaults": [
    {"id": "v1", "details": {"name": "Vacaciones"}, "balance": "300.25", "currencyCode": "USDT", "rate": "12.00%"},
    {"id": "v2", "details": {"name": "Pesos"}, "balance": "5000", "currencyCode": "ARS", "rate": "35.00%"},
    {"id": "v3", "details": {"name": "Fondo"}, "balance": "20", "currencyCode": "USD", "rate": "4.00%"}]}
VAULT_DETAIL = {
    "v1": {"id": "v1", "details": {"name": "Vacaciones"}, "balance": "300.25", "currencyCode": "USDT", "rate": "12.00%",
           "earned": {"total": "1.2345", "today": "0.0101", "yesterday": "0.01", "week": "0.07", "month": "0.1",
                      "year": "1.2"}},
    "v2": {"id": "v2", "balance": "5000", "currencyCode": "ARS", "rate": "35.00%",
           "earned": {"total": "100", "today": "5", "month": "50"}},
    "v3": {"id": "v3", "balance": "20", "currencyCode": "USD", "rate": "4.00%",
           "earned": {"total": "0.2", "today": "0", "month": "0.2"}},
}
CONTACTS = {"contacts": [
    {"id": "c1", "name": "Mamá", "tier": "favorite", "addresses": [
        {"addressType": "BANK_ACCOUNT", "address": "0011223344556677"},
        {"addressType": "PHONE", "address": "+51999888777"}]},
    {"id": "c2", "name": "Ana Pérez", "addresses": [{"addressType": "BELO_TAG", "address": "anaperez"}]}]}
CONTACT_DETAIL = {"c1": {"id": "c1", "name": "Mamá", "addresses": [
    {"addressType": "BANK_ACCOUNT", "address": "0011223344556677"},
    {"addressType": "PHONE", "address": "+51999888777"}, {"addressType": "OTRO"}]}}
DEPOSITS = {"USDT": {"addresses": [{"currency": "USDT", "network": "TRON", "address": "TXyz123"},
                                   {"currency": "USDT", "network": "ETHEREUM", "address": "0xabc"}]},
            "USDC": [{"currency": "USDC", "network": "POLYGON", "address": "0xdef"}]}
TX = {"id": "t1", "type": "deposit", "status": "pending", "amount": "12.30", "currency": "USDT",
      "createdAt": "2026-11-27T10:00:00Z", "description": "Cobro", "counterparty": {"name": "Cliente"}}


class Mcp:
    """MCP de belo: un resultado (o `ToolFailure`) por herramienta; registra cada llamada."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.sessions = 0
        self.handlers = {
            "belo_get_balances": BALANCES, "belo_list_transactions": {"transactions": []}, "belo_list_vaults": VAULTS,
            "belo_get_vault": lambda a: VAULT_DETAIL.get(a["vaultId"], ToolFailure()),
            "belo_list_contacts": CONTACTS,
            "belo_get_contact": lambda a: CONTACT_DETAIL.get(a["contactId"], ToolFailure()),
            "belo_get_deposit_addresses": lambda a: DEPOSITS[a["currency"]],
            "belo_get_transaction": lambda a: TX if a["transactionId"] == "t1" else ToolFailure(),
        }

    async def call_tools(self, access_token, calls):
        self.sessions += 1
        out = []
        for name, args in calls:
            self.calls.append((name, args))
            h = self.handlers.get(name, ToolFailure())
            out.append(h(args) if callable(h) else h)
        return out

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]


@pytest.fixture
def reader():                       # sustituye al lector de test_belo_link para el fixture `web` compartido
    return Mcp()


# ------------------------------------------------------------------------------------------ normalizador
def test_la_lista_cerrada_son_8_herramientas_de_lectura():
    assert sorted(READ_TOOLS.values()) == sorted([
        "belo_get_balances", "belo_get_deposit_addresses", "belo_get_transaction", "belo_get_vault", "belo_get_contact",
        "belo_list_contacts", "belo_list_transactions", "belo_list_vaults"])
    assert {"contacts:read", "deposits:read", "account:read", "transactions:read", "vaults:read"} <= set(SCOPE.split())
    assert set(TOOL_SCOPES.values()) <= set(SCOPE.split())


def test_detalle_de_alcancia_con_montos_decimales_exactos():
    d = norm.vault_detail(VAULT_DETAIL["v1"])
    assert d == {"name": "Vacaciones", "currency": "USDT", "balance": "300.25", "rate": "12.00%",
                 "earned": {"today": "0.0101", "month": "0.1", "total": "1.2345"}}
    assert norm.vault_detail({"vault": VAULT_DETAIL["v1"]})["name"] == "Vacaciones"            # envuelto
    assert norm.vault_detail({"earned": None}) is None and norm.vault_detail("x") is None


def test_el_decimal_no_pasa_por_float():
    d = norm.vault_detail({"id": "v", "balance": Decimal("0.1000000000000000055"), "currency": "USDT",
                           "earned": {"month": Decimal("0.30000000000000004441")}})
    assert d["earned"]["month"] == "0.30000000000000004441" and d["balance"] == "0.1000000000000000055"


def test_contactos_enmascarados_hasta_30_y_el_numero_completo_no_sale_en_la_lista():
    rows = norm.contacts({"contacts": [{"id": f"c{i}", "name": f"P{i}", "addresses": [
        {"addressType": "BANK_ACCOUNT", "address": "0011223344556677"}]} for i in range(45)]})
    assert len(rows) == 30
    assert rows[0] == {"id": "c0", "name": "P0",
                       "accounts": [{"kind": "bank_account", "type_label": "Cuenta bancaria", "masked": "********6677"}]}
    assert "0011223344556677" not in str(rows)


def test_contacto_completo_descarta_cuentas_sin_dato_y_mapea_el_tipo():
    c = norm.contact(CONTACT_DETAIL["c1"])
    assert [(a["kind"], a["address"]) for a in c["accounts"]] == [("bank_account", "0011223344556677"),
                                                                  ("phone", "+51999888777")]
    assert norm.destination_kind("INTERNATIONAL_ACCOUNT") == "bank_account"
    assert norm.destination_kind("belo-user") == "belo_tag" and norm.destination_kind("MOBILE_PHONE") == "phone"
    assert norm.contact({"name": "sin id"}) is None
    assert norm.mask_value("1234") == "****" and norm.mask_value("abcdefghijklmnop") == "********mnop"


def test_direcciones_de_deposito_planas_o_con_redes_anidadas():
    flat = norm.deposit_addresses(DEPOSITS["USDT"], "USDT")
    assert [(a["network"], a["address"]) for a in flat] == [("TRON", "TXyz123"), ("ETHEREUM", "0xabc")]
    nested = norm.deposit_addresses({"currency": "USDC", "networks": [{"network": "BASE", "address": "0x1", "memo": "7"}]})
    assert nested == [{"currency": "USDC", "network": "BASE", "address": "0x1", "memo": "7"}]
    assert norm.deposit_addresses([{"currency": "USDT", "network": "TRON"}]) == []            # sin dirección no hay nada


@pytest.mark.parametrize("raw,state", [("pending", "pending"), ("SUCCESS", "success"), ("completed", "success"),
                                       ("failed", "failed"), ("algo-raro", "unknown")])
def test_estado_del_movimiento_cerrado_y_sin_adivinar(raw, state):
    assert norm.transaction_detail({**TX, "status": raw})["status"] == state
    d = norm.transaction_detail(TX)
    assert d["amount"] == "12.3" and d["counterparty"] == "Cliente" and d["status_label"] == "En proceso"


def test_el_error_de_permiso_se_distingue_de_otros_errores():
    class Block:
        text = "Forbidden: missing permission contacts:read"

    class Res:
        is_error, content, structured_content = True, [Block()], None

    assert _decode(Res()).denied is True
    Block.text = "internal error"
    assert _decode(Res()).denied is False
    assert _looks_denied("Unknown tool: belo_list_contacts") and not _looks_denied("contact c9 not found")
    assert ToolFailure().denied is False


# ------------------------------------------------------------------------------------------ API: demo y sin vínculo
@pytest.mark.parametrize("path", ["/belo/contacts", "/belo/contacts/c1", "/belo/deposit-addresses", "/belo/transactions/t1"])
def test_en_la_demo_las_lecturas_nuevas_no_existen(web, path):
    client, _ = web
    demo = Api(client)
    demo.login()
    assert demo.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/belo/contacts", "/belo/contacts/c1", "/belo/deposit-addresses", "/belo/transactions/t1"])
def test_sin_vinculo_no_se_llama_a_belo(web, reader, path):
    client, _ = web
    assert owner(client).get(path).json() == {"status": "not_connected"}
    assert reader.calls == []


def test_sin_sesion_no_hay_acceso(web):
    client, _ = web
    assert client.get("/api/v1/belo/contacts").status_code == 401


# ------------------------------------------------------------------------------------------ API: contactos
def test_contactos_con_busqueda_enmascarados_y_con_cache_de_60_s(web, reader):
    client, _ = web
    api = connected(client)
    body = api.get("/belo/contacts").json()
    assert body["status"] == "ok" and [c["name"] for c in body["contacts"]] == ["Mamá", "Ana Pérez"]
    assert body["contacts"][0]["accounts"][0]["masked"] == "********6677"
    assert "0011223344556677" not in str(body) and "+51999888777" not in str(body)
    api.get("/belo/contacts")
    assert reader.names().count("belo_list_contacts") == 1                         # segunda lectura: de caché
    api.get("/belo/contacts", params={"search": "  Ana  "})
    assert ("belo_list_contacts", {"search": "Ana"}) in reader.calls                # búsqueda normalizada


def test_contacto_completo_rellena_y_no_se_guarda_en_cache_del_navegador(web, reader):
    client, _ = web
    api = connected(client)
    r = api.get("/belo/contacts/c1")
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["status"] == "ok" and body["contact"]["accounts"][0] == {
        "kind": "bank_account", "type_label": "Cuenta bancaria", "masked": "********6677", "address": "0011223344556677"}
    assert ("belo_get_contact", {"contactId": "c1"}) in reader.calls
    assert api.get("/belo/contacts/c9").json() == {"status": "unavailable"}
    assert api.get("/belo/contacts/..%2Fx").status_code in (400, 404)
    assert api.get("/belo/contacts/a b").status_code == 400                          # id fuera de la lista de caracteres


def test_el_numero_completo_no_llega_a_los_logs(web, caplog):
    client, _ = web
    api = connected(client)
    with caplog.at_level(logging.DEBUG):
        api.get("/belo/contacts")
        api.get("/belo/contacts/c1")
    assert "0011223344556677" not in caplog.text and "+51999888777" not in caplog.text


def test_sin_contacts_read_en_el_vinculo_pide_reconectar_sin_llamar_a_belo(web, oauth, reader):
    client, _ = web
    oauth.token_body["scope"] = OLD_SCOPE
    api = connected(client)
    before = len(reader.calls)
    assert api.get("/belo/contacts").json() == {"status": "missing_permission"}
    assert api.get("/belo/contacts/c1").json() == {"status": "missing_permission"}
    assert api.get("/belo/deposit-addresses").json() == {"status": "missing_permission"}
    assert len(reader.calls) == before
    assert api.get("/belo/summary").json()["connected"] is True                     # lo demás sigue funcionando
    assert api.get("/belo/transactions/t1").json()["status"] == "ok"                # transactions:read sí estaba


def test_si_belo_responde_sin_permiso_tambien_se_pide_reconectar(web, reader):
    client, _ = web
    api = connected(client)                                                       # el vínculo dice tenerlo; belo lo niega
    reader.handlers["belo_list_contacts"] = ToolFailure(denied=True)
    reader.handlers["belo_get_deposit_addresses"] = ToolFailure(denied=True)
    assert api.get("/belo/contacts").json() == {"status": "missing_permission"}
    assert api.get("/belo/deposit-addresses").json() == {"status": "missing_permission"}


def test_un_fallo_de_belo_no_rompe_y_no_se_cachea(web, reader, caplog):
    client, _ = web
    api = connected(client)
    reader.handlers["belo_list_contacts"] = ToolFailure()
    with caplog.at_level(logging.INFO):
        assert api.get("/belo/contacts").json() == {"status": "unavailable"}
    assert "belo_contacts_failed" in caplog.text
    reader.handlers["belo_list_contacts"] = CONTACTS
    assert api.get("/belo/contacts").json()["status"] == "ok"


# ------------------------------------------------------------------------------------------ API: depósito y movimiento
def test_direcciones_de_deposito_usdt_y_usdc_con_su_red(web, reader):
    client, _ = web
    api = connected(client)
    body = api.get("/belo/deposit-addresses").json()
    assert body["status"] == "ok"
    assert [(a["currency"], a["network"]) for a in body["addresses"]] == [
        ("USDT", "TRON"), ("USDT", "ETHEREUM"), ("USDC", "POLYGON")]
    assert ("belo_get_deposit_addresses", {"currency": "USDT"}) in reader.calls
    assert ("belo_get_deposit_addresses", {"currency": "USDC"}) in reader.calls
    assert reader.sessions == 1                                                   # las dos monedas, una sola sesión


def test_si_una_moneda_falla_se_muestra_la_otra(web, reader):
    client, _ = web
    api = connected(client)
    reader.handlers["belo_get_deposit_addresses"] = lambda a: DEPOSITS["USDC"] if a["currency"] == "USDC" else ToolFailure()
    body = api.get("/belo/deposit-addresses").json()
    assert body["status"] == "ok" and [a["currency"] for a in body["addresses"]] == ["USDC"]


def test_detalle_de_un_movimiento_real_y_su_estado_actual(web, reader):
    client, _ = web
    api = connected(client)
    body = api.get("/belo/transactions/t1").json()
    assert body["status"] == "ok"
    t = body["transaction"]
    assert (t["status"], t["status_label"], t["amount"], t["currency"]) == ("pending", "En proceso", "12.3", "USDT")
    assert ("belo_get_transaction", {"transactionId": "t1"}) in reader.calls
    assert api.get("/belo/transactions/t404").json() == {"status": "unavailable"}


def test_las_herramientas_nuevas_son_de_lectura(web, reader):
    client, _ = web
    api = connected(client)
    for path in ("/belo/contacts", "/belo/contacts/c1", "/belo/deposit-addresses", "/belo/transactions/t1"):
        api.get(path)
    assert set(reader.names()) <= set(READ_TOOLS.values())
    assert not [n for n in reader.names() if any(w in n for w in ("transfer", "swap", "send", "withdraw", "create"))]


# ------------------------------------------------------------------------------------------ rendimiento real
@pytest.fixture
def real_settings(settings, tmp_path):
    return replace(settings, belo_token_key=KEY, belo_link_db_path=str(tmp_path / "belo_link.sqlite"))


@pytest.fixture
def mcp():
    return Mcp()


@pytest.fixture
def c(real_settings, clock, prices, mcp):
    return make(real_settings, clock, prices, belo_mcp_reader=mcp)


def link(c, space_id: str, scope: str | None = SCOPE) -> None:
    tokens = {"access_token": "a", "refresh_token": "r", "client_id": "cid", "redirect_uri": "https://x/cb",
              "expires_at": iso(c.clock() + timedelta(hours=1))}
    if scope is not None:
        tokens["scope"] = scope
    c.belo_link.store.save_tokens(space_id, tokens, c.clock())


async def real_owner(c, **kw) -> str:
    sid = await new_space(c, kind="owner")
    link(c, sid, **kw)
    return sid


async def test_el_rendimiento_real_reemplaza_al_simulado_en_el_panel_y_en_tu_mes(c, mcp, clock):
    sid = await real_owner(c)
    month = business_month(clock.now, "America/Lima")
    p = Presenter(c)
    y = (await p.balances(sid, month))["goal"]["yield_month"]
    assert y["data_source"] == "belo_real" and y["simulated"] is False
    real = y["real"]
    assert real["status"] == "ok" and real["currency"] == "USD" and real["partial"] is False
    assert real["total_month"] == "0.3"                       # 0.1 USDT + 0.2 USD; los pesos no se suman a dólares
    assert [v["name"] for v in real["vaults"]] == ["Vacaciones", "Pesos", "Fondo"]
    assert real["vaults"][0] == {"name": "Vacaciones", "currency": "USDT", "rate": "12.00%", "balance": "300.25",
                                 "earned_today": "0.0101", "earned_month": "0.1", "earned_total": "1.2345"}
    assert all(isinstance(v["earned_month"], str) for v in real["vaults"])
    assert (await p.summary(sid, month))["yield"]["data_source"] == "belo_real"
    assert mcp.names().count("belo_get_vault") == 3 and mcp.names().count("belo_list_vaults") == 1


async def test_el_rendimiento_real_usa_cache_de_60_s(c, mcp, clock):
    sid = await real_owner(c)
    month = business_month(clock.now, "America/Lima")
    await Presenter(c).yield_json(sid, month)
    await Presenter(c).yield_json(sid, month)
    assert mcp.names().count("belo_list_vaults") == 1
    clock.now += timedelta(seconds=61)
    await Presenter(c).yield_json(sid, month)
    assert mcp.names().count("belo_list_vaults") == 2


async def test_sin_alcancias_el_panel_lo_dice(c, mcp, clock):
    mcp.handlers["belo_list_vaults"] = {"vaults": []}
    sid = await real_owner(c)
    y = await Presenter(c).yield_json(sid, business_month(clock.now, "America/Lima"))
    assert y["real"]["status"] == "no_vaults" and y["real"]["vaults"] == [] and y["real"]["total_month"] == "0"
    assert "belo_get_vault" not in mcp.names()


async def test_sin_vaults_read_o_con_belo_caido_el_rendimiento_dice_por_que(c, mcp, clock):
    month = business_month(clock.now, "America/Lima")
    sin_permiso = await real_owner(c, scope=OLD_SCOPE.replace("vaults:read ", ""))
    assert (await Presenter(c).yield_json(sin_permiso, month))["real"]["status"] == "missing_permission"
    caido = await real_owner(c)
    mcp.handlers["belo_list_vaults"] = ToolFailure()
    assert (await Presenter(c).yield_json(caido, month))["real"]["status"] == "unavailable"


async def test_una_alcancia_sin_detalle_se_marca_parcial_sin_inventar_cifras(c, mcp, clock):
    mcp.handlers["belo_get_vault"] = lambda a: VAULT_DETAIL["v1"] if a["vaultId"] == "v1" else ToolFailure()
    sid = await real_owner(c)
    real = (await Presenter(c).yield_json(sid, business_month(clock.now, "America/Lima")))["real"]
    assert real["partial"] is True and real["total_month"] == "0.1"
    assert real["vaults"][1]["earned_month"] is None


async def test_la_demo_de_lucia_no_cambia_y_no_llama_a_belo(c, mcp, clock):
    demo = await new_space(c)
    owner_sin_vinculo = await new_space(c, kind="owner")
    month = business_month(clock.now, "America/Lima")
    for sid in (demo, owner_sin_vinculo):
        y = await Presenter(c).yield_json(sid, month)
        assert y is None or ("real" not in y and y.get("data_source") is None)
    y = await Presenter(c).yield_json(demo, month)
    assert y["simulated"] is True and y["label"].endswith("simulado")
    assert mcp.calls == []


async def test_los_cobros_reales_exponen_el_id_de_belo_y_los_simulados_no(c):
    p = Presenter(c)
    base = {"id": "m1", "amount_minor": 100, "counterparty": "Cliente", "occurred_at": "2026-11-27T10:00:00.000Z"}
    real = p.collection_json({**base, "provider": "mcp", "provider_ref": "t1"}, "America/Lima")
    sim = p.collection_json({**base, "provider": "simulated", "provider_ref": "sim-1"}, "America/Lima")
    assert real["belo_ref"] == "t1" and "belo_ref" not in sim


def test_un_vinculo_vencido_en_contactos_responde_200_reauth_para_que_el_onboarding_siga(web, monkeypatch):
    from apoyo.belo.mcp_link import ReauthRequired
    from apoyo.belo.real import RealBelo
    client, _ = web
    api = connected(client)

    async def expired(self, space_id, term):
        raise ReauthRequired("token vencido")

    monkeypatch.setattr(RealBelo, "contacts", expired)
    r = api.get("/belo/contacts")
    assert (r.status_code, r.json()) == (200, {"status": "reauth"})
