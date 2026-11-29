"""F-17: cuentas con Firebase. La verificación del ID token se prueba con llaves propias (sin red) y la API con un
verificador falso; nada de esto toca Google."""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from dataclasses import replace

import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.auth import AuthUnavailable, FirebaseVerifier, Identity, InvalidToken
from apoyo.config import Settings

from . import telegram_fakes as fk
from .conftest import ORIGIN, Api

PROJECT = "proyecto-de-prueba"


# ------------------------------------------------------------------ llaves y tokens propios
def _keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    return key, pem


KEY, CERT_PEM = _keypair()
OTHER_KEY, _ = _keypair()


def make_token(*, key=KEY, kid="k1", alg="RS256", **over) -> str:
    now = int(time.time())
    claims = {"iss": f"https://securetoken.google.com/{PROJECT}", "aud": PROJECT, "sub": "uid-lucia",
              "iat": now - 5, "exp": now + 3600, "auth_time": now - 5, "email": "lu@example.com", "name": "Lu Mora",
              "firebase": {"sign_in_provider": "google.com"}}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid})


class Certs:
    def __init__(self, certs=None, fail=False):
        self.certs, self.fail, self.calls = certs or {"k1": CERT_PEM}, fail, 0

    async def __call__(self):
        self.calls += 1
        if self.fail:
            raise ConnectionError("sin red")
        return self.certs, 3600


def verifier(certs=None, mono=None):
    return FirebaseVerifier(PROJECT, certs or Certs(), **({"monotonic": mono} if mono else {}))


async def test_token_valido_devuelve_la_identidad():
    who = await verifier().verify(make_token())
    assert who == Identity("uid-lucia", "lu@example.com", "Lu Mora", "google.com")


@pytest.mark.parametrize("over", [
    {"aud": "otro-proyecto"},
    {"iss": "https://securetoken.google.com/otro-proyecto"},
    {"iss": "https://accounts.google.com"},
    {"exp": int(time.time()) - 600},
    {"iat": int(time.time()) + 3600},
    {"sub": ""},
    {"sub": None},
    {"auth_time": int(time.time()) + 3600},
])
async def test_token_con_reclamos_malos_se_rechaza(over):
    with pytest.raises(InvalidToken):
        await verifier().verify(make_token(**over))


async def test_firma_ajena_algoritmo_distinto_y_kid_desconocido_se_rechazan():
    v = verifier()
    with pytest.raises(InvalidToken):
        await v.verify(make_token(key=OTHER_KEY))                       # firmado con otra llave
    with pytest.raises(InvalidToken):
        await v.verify(make_token(kid="desconocido"))
    with pytest.raises(InvalidToken):
        await v.verify(jwt.encode({"sub": "x"}, "s" * 40, algorithm="HS256", headers={"kid": "k1"}))
    unsigned = jwt.encode({"sub": "x", "aud": PROJECT}, None, algorithm="none", headers={"kid": "k1"})
    with pytest.raises(InvalidToken):
        await v.verify(unsigned)
    for junk in ("", "no-es-un-jwt", "a" * 5000):
        with pytest.raises(InvalidToken):
            await v.verify(junk)


async def test_los_certificados_se_cachean_y_un_kid_nuevo_los_refresca():
    clock = [0.0]
    certs = Certs()
    v = verifier(certs, mono=lambda: clock[0])
    await v.verify(make_token())
    await v.verify(make_token())
    assert certs.calls == 1
    certs.certs = {"k1": CERT_PEM, "k2": CERT_PEM}
    clock[0] = 61                                   # pasó el mínimo entre descargas: un kid nuevo vale la pena
    await v.verify(make_token(kid="k2"))
    assert certs.calls == 2


async def test_un_kid_desconocido_no_fuerza_mas_de_una_descarga_por_minuto():
    clock = [0.0]
    certs = Certs()
    v = verifier(certs, mono=lambda: clock[0])
    await v.verify(make_token())
    for i in range(20):                             # basura con kids distintos, uno tras otro
        clock[0] += 1
        with pytest.raises(InvalidToken):
            await v.verify(make_token(kid=f"inventado-{i}"))
    assert certs.calls == 1
    clock[0] = 61
    with pytest.raises(InvalidToken):
        await v.verify(make_token(kid="otro"))
    assert certs.calls == 2
    await v.verify(make_token())                    # y el kid bueno sigue entrando con la caché


async def test_si_google_falla_tampoco_se_insiste_antes_de_un_minuto():
    clock = [0.0]
    certs = Certs(fail=True)
    v = verifier(certs, mono=lambda: clock[0])
    for _ in range(5):
        clock[0] += 1
        with pytest.raises(AuthUnavailable):
            await v.verify(make_token())
    assert certs.calls == 1
    clock[0] = 61
    with pytest.raises(AuthUnavailable):
        await v.verify(make_token())
    assert certs.calls == 2


async def test_certificados_vencidos_se_vuelven_a_pedir():
    clock = [0.0]
    certs = Certs()
    v = verifier(certs, mono=lambda: clock[0])
    await v.verify(make_token())
    clock[0] = 3601
    await v.verify(make_token())
    assert certs.calls == 2


async def test_si_google_no_responde_es_indisponible_no_token_invalido():
    with pytest.raises(AuthUnavailable):
        await verifier(Certs(fail=True)).verify(make_token())


# ------------------------------------------------------------------ API con verificador falso
class FakeIdentity:
    """Acepta tokens `ok:<uid>:<nombre>:<correo>`; cualquier otra cosa es inválida."""

    def __init__(self):
        self.down = False

    async def verify(self, id_token: str) -> Identity:
        if self.down:
            raise AuthUnavailable("caído")
        parts = id_token.split(":")
        if parts[0] != "ok" or len(parts) not in (4, 5):
            raise InvalidToken("falso")
        verified = not (len(parts) == 5 and parts[4] == "sin-verificar")
        return Identity(parts[1], parts[3] or None, parts[2] or None, "google.com", verified)


def tok(uid="uid-lucia", name="Lu Mora", email="lu@example.com", verified=True):
    return f"ok:{uid}:{name}:{email}" + ("" if verified else ":sin-verificar")


@pytest.fixture
def ident():
    return FakeIdentity()


@pytest.fixture
def web(settings, clock, prices, ident):
    app = create_app(settings, clock=clock, prices=prices, id_verifier=ident)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


def login(client, token, origin=ORIGIN):
    return client.post("/api/v1/session/firebase", json={"id_token": token}, headers={"Origin": origin})


def as_api(client, body) -> Api:
    a = Api(client)
    a.csrf = body["csrf_token"]
    return a


def test_primer_ingreso_crea_un_espacio_vacio_y_propio(web):
    client, c = web
    r = login(client, tok())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "owner" and body["created"] is True
    api = as_api(client, body)
    space = c.ledger.space(body["space_id"])
    assert (space["kind"], space["owner_uid"], space["persona_key"]) == ("owner", "uid-lucia", "owner")
    state = api.get("/state").json()
    assert state["persona"]["display_name"] == "Lu Mora" and state["mandate_version"] is None
    mandate = api.get("/mandate").json()
    assert mandate["mandate"] is None and mandate["beneficiaries"] == []
    assert [d["kind"] for d in mandate["own_destinations"]] == ["own_goal"]       # sin Lucía: nada más
    assert api.get("/session").json() == {"space_id": body["space_id"], "csrf_token": body["csrf_token"],
                                          "kind": "owner"}
    assert api.get("/feed").json() == {"intents": []}


def test_el_espacio_sobrevive_a_cambiar_de_dispositivo(web):
    client, c = web
    first = login(client, tok()).json()
    client.cookies.clear()                                  # otro dispositivo: sin cookie
    again = login(client, tok(name="Otro Nombre")).json()
    assert again["created"] is False and again["space_id"] == first["space_id"]
    assert again["csrf_token"] != first["csrf_token"]
    assert c.ledger.space(first["space_id"])["owner_name"] == "Lu Mora"
    assert len(c.ledger._all("SELECT id FROM spaces WHERE kind='owner'")) == 1


def test_dos_cuentas_dos_espacios_aislados(web):
    client, c = web
    a = login(client, tok("uid-a", "Ana", "a@x.com")).json()
    pa = as_api(client, a)
    pa.post("/pause", {"paused": True})
    client.cookies.clear()
    b = login(client, tok("uid-b", "Beto", "b@x.com")).json()
    assert a["space_id"] != b["space_id"]
    assert as_api(client, b).get("/state").json()["paused"] is False


def test_la_demo_sigue_siendo_un_espacio_anonimo_sembrado_por_visitante(web):
    client, c = web
    demo1 = Api(client).login()
    s1 = client.get("/api/v1/session").json()
    assert s1["kind"] == "demo" and demo1["kind"] == "demo"
    assert Api(client).get("/state").json()["persona"]["display_name"] == "Lucía Ferreyra"
    client.cookies.clear()
    demo2 = Api(client).login()
    assert demo1["space_id"] != demo2["space_id"]
    assert all(r["owner_uid"] is None for r in c.ledger._all("SELECT owner_uid FROM spaces WHERE kind='demo'"))


def test_nombre_de_respaldo_es_el_correo_sin_el_dominio(web):
    client, c = web
    body = login(client, tok("uid-c", "", "carla.ruiz@example.com")).json()
    assert as_api(client, body).get("/state").json()["persona"]["display_name"] == "carla.ruiz"


def test_token_invalido_no_abre_sesion(web, ident):
    client, _ = web
    r = login(client, "basura")
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_TOKEN"
    assert "set-cookie" not in r.headers
    ident.down = True
    r = login(client, tok())
    assert r.status_code == 503 and r.json()["error"]["code"] == "AUTH_UNAVAILABLE"


def test_exige_origin_y_cuerpo_estricto(web):
    client, _ = web
    assert login(client, tok(), origin="https://evil.example").status_code == 403
    r = client.post("/api/v1/session/firebase", json={"id_token": tok(), "uid": "otro"}, headers={"Origin": ORIGIN})
    assert r.status_code == 422
    r = client.post("/api/v1/session/firebase", json={}, headers={"Origin": ORIGIN})
    assert r.status_code == 422


def test_sin_firebase_configurado_la_ruta_no_existe_y_la_demo_funciona(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices)
    with TestClient(app, base_url=ORIGIN) as client:
        assert login(client, tok()).status_code == 404
        assert Api(client).login()["kind"] == "demo"


def test_con_project_id_se_arma_el_verificador_de_firebase(settings, clock, prices):
    app = create_app(replace(settings, firebase_project_id=PROJECT), clock=clock, prices=prices)
    assert isinstance(app.state.container.identity, FirebaseVerifier)
    assert app.state.container.identity.project_id == PROJECT


def test_limite_de_intentos_de_login_por_ip(settings, clock, prices, ident):
    app = create_app(replace(settings, login_rate_per_hour=3), clock=clock, prices=prices, id_verifier=ident)
    with TestClient(app, base_url=ORIGIN) as client:
        assert [login(client, "x").status_code for _ in range(3)] == [401, 401, 401]
        r = login(client, "x")
        assert r.status_code == 429 and "retry-after" in r.headers


def test_logout_quita_la_cookie_y_exige_origin(web):
    client, _ = web
    body = login(client, tok()).json()
    assert client.post("/api/v1/session/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/v1/session/logout", headers={"Origin": ORIGIN}).status_code == 200
    client.cookies.clear()
    assert client.get("/api/v1/state").status_code == 401
    assert body["space_id"]


async def test_entradas_simultaneas_de_la_misma_cuenta_no_duplican_el_espacio(settings, clock, prices, ident):
    import httpx
    app = create_app(settings, clock=clock, prices=prices, id_verifier=ident)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
        rs = await asyncio.gather(*[
            client.post("/api/v1/session/firebase", json={"id_token": tok()}, headers={"Origin": ORIGIN})
            for _ in range(4)])
    assert {r.status_code for r in rs} == {200}
    assert len({r.json()["space_id"] for r in rs}) == 1 and sum(r.json()["created"] for r in rs) == 1


def test_el_espacio_propio_acepta_cobros_de_prueba_y_firmar_su_plan(web):
    client, c = web
    api = as_api(client, login(client, tok()).json())
    r = api.collect()
    assert r.status_code == 200, r.text
    assert api.get("/state").json()["period"]["collections_count"] == 1


def test_el_vinculo_de_telegram_queda_en_el_espacio_de_la_cuenta(settings, clock, prices, ident):
    tg = fk.FakeTelegram()
    s = replace(settings, telegram_mode="polling", telegram_bot_token="123456:FAKE-TOKEN-VALUE",
                telegram_bot_username="belo_bot")
    app = create_app(s, clock=clock, prices=prices, llm=fk.FakeLLM(), telegram_api=tg, id_verifier=ident)
    with TestClient(app, base_url=ORIGIN) as client:
        c = app.state.container
        body = login(client, tok()).json()
        r = as_api(client, body).post("/telegram/owner-invite")
        assert r.status_code == 200 and r.json()["url"].startswith("https://t.me/")
        invite = c.ledger._one("SELECT * FROM telegram_invites")
        assert invite["space_id"] == body["space_id"] and invite["role"] == "owner"
        # otro dispositivo, misma cuenta: el mismo espacio, con su invitación
        client.cookies.clear()
        again = login(client, tok()).json()
        assert again["space_id"] == body["space_id"]
        assert as_api(client, again).get("/state").json()["telegram"]["mode"] == "polling"


def test_solo_un_espacio_owner_puede_tener_uid(settings, clock, prices):
    app = create_app(settings, clock=clock, prices=prices)
    c = app.state.container
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        c.ledger.create_space(kind="demo", provider="simulated", persona_key="demo_default", timezone="America/Lima",
                              ip_hash=None, now=c.clock(), owner_uid="uid-x")
    c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone="America/Lima",
                          ip_hash=None, now=c.clock(), owner_uid="uid-x")
    with pytest.raises(sqlite3.IntegrityError):
        c.ledger.create_space(kind="owner", provider="simulated", persona_key="owner", timezone="America/Lima",
                              ip_hash=None, now=c.clock(), owner_uid="uid-x")


def test_settings_from_env_lee_el_project_id(monkeypatch):
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "  proyecto-x ")
    assert Settings.from_env().firebase_project_id == "proyecto-x"
    monkeypatch.delenv("FIREBASE_PROJECT_ID")
    assert Settings.from_env().firebase_project_id is None


def test_el_espacio_vacio_arma_su_plan_registrando_sus_propias_cuentas(web):
    from .helpers import LUCIA_DICT
    client, _ = web
    api = as_api(client, login(client, tok()).json())
    ben = api.post("/beneficiaries", {"display_name": "Graciela", "relationship": "mamá"}).json()
    sup = api.post("/destinations", {"kind": "bank_account", "address": "0170000000000012345678", "label": "Graciela",
                                     "beneficiary_id": ben["id"], "secret_word": "mandarina",
                                     "secret_shared_by_call": True})
    assert sup.status_code == 200, sup.text
    rent = api.post("/destinations", {"kind": "biller", "address": "alquiler", "label": "Alquiler"})
    assert rent.status_code == 200, rent.text
    rules = {**LUCIA_DICT,
             "obligations": [{**LUCIA_DICT["obligations"][0], "destination_id": rent.json()["destination"]["id"]}],
             "support": [{**LUCIA_DICT["support"][0], "beneficiary_id": ben["id"],
                          "destination_id": sup.json()["destination"]["id"]}]}
    signed = api.post("/mandate", {"base_version": 0, "rules": rules, "acknowledged_warnings": []})
    assert signed.status_code == 200, signed.text
    assert api.get("/state").json()["mandate_version"] == 1


async def test_email_verified_solo_es_verdadero_si_el_token_lo_dice_con_true():
    assert (await verifier().verify(make_token(email_verified=True))).email_verified is True
    for over in (False, "true", 1, None):
        assert (await verifier().verify(make_token(email_verified=over))).email_verified is False
