"""F-13 · API: POST /beneficiaries, /destinations, /destinations/{id}/secret y /demo/beneficiary-reply."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app

from .conftest import ORIGIN, Api
from .f13_helpers import WORD, FakeInvites, SpyNotifier

NEW_ACCOUNT = "0170000000000099887766"


@pytest.fixture
def invites():
    return FakeInvites()


@pytest.fixture
def notifier():
    return SpyNotifier()


@pytest.fixture
def api(settings, clock, prices, invites, notifier):
    app = create_app(settings, clock=clock, prices=prices, invites=invites, notifier=notifier)
    with TestClient(app, base_url=ORIGIN) as client:
        a = Api(client)
        a.login()
        a.app = app
        yield a


def family(api, name="Tomás"):
    return next(b for b in api.get("/mandate").json()["beneficiaries"] if b["display_name"] == name)


def body(api, **over):
    base = {"beneficiary_id": family(api)["id"], "kind": "bank_account", "address": NEW_ACCOUNT,
            "label": "Tomás · cuenta nueva", "secret_word": WORD, "secret_shared_by_call": True}
    return {**base, **over}


def pending(api, **over):
    r = api.post("/destinations", body(api, **over))
    assert r.status_code == 200, r.text
    return r.json()["destination"]


def codes(r):
    return [(d["path"], d["code"]) for d in r.json()["error"]["details"]]


# ---------------------------------------------------------------- beneficiarios
def test_crear_un_beneficiario(api):
    r = api.post("/beneficiaries", {"display_name": "  Abuela Rosa ", "relationship": "abuela"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["display_name"], b["relationship"], b["telegram_linked"], b["destinations"]) == (
        "Abuela Rosa", "abuela", False, [])
    assert any(x["id"] == b["id"] for x in api.get("/mandate").json()["beneficiaries"])


@pytest.mark.parametrize("payload", [{"display_name": "", "relationship": "x"},
                                     {"display_name": "x" * 61, "relationship": "x"},
                                     {"display_name": "x", "relationship": "  "}, {"display_name": "x"},
                                     {"display_name": "x", "relationship": "y", "extra": 1}])
def test_beneficiario_invalido(api, payload):
    r = api.post("/beneficiaries", payload)
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_telegram_linked_lo_pinta_el_emisor_de_invitaciones(api, invites):
    tomas = family(api)
    assert tomas["telegram_linked"] is False
    invites.linked.add(tomas["id"])
    assert family(api)["telegram_linked"] is True
    assert family(api, "Graciela")["telegram_linked"] is False


# ---------------------------------------------------------------- destino nuevo
def test_destino_nuevo_queda_pendiente_con_invitacion_e_instrucciones(api, invites, notifier):
    r = api.post("/destinations", body(api))
    assert r.status_code == 200, r.text
    out = r.json()
    d = out["destination"]
    assert (d["kind"], d["provenance"], d["replaces_destination_id"], d["label"]) == (
        "bank_account", "user_registered", None, "Tomás · cuenta nueva")
    assert d["masked_address"].endswith("7766") and NEW_ACCOUNT not in r.text
    v = d["verification"]
    assert (v["status"], v["failed_attempts_24h"], v["max_failed_attempts"], v["held_reason"]) == (
        "pending_verification", 0, 3, None)
    assert v["status_since"].endswith("Z")
    assert out["invite"] == {"url": "https://t.me/apoyo_bot?start=tok1", "expires_at": "2026-12-01T14:00:00.000Z",
                             "expires_local": "mar 1-dic 09:00"}
    assert out["instructions"] == ("Llama a Tomás y dile la palabra. No la mandes por mensaje. "
                                   "Después pásale este link para que la confirme.")
    assert invites.issued[0][1:3] == ("beneficiary", family(api)["id"])
    assert notifier.kinds() == ["verification_requested"]
    assert WORD not in r.text


def test_si_el_familiar_ya_tiene_chat_no_hay_invitacion_y_el_bot_le_pregunta_solo(api, invites, notifier):
    invites.linked.add(family(api)["id"])
    out = api.post("/destinations", body(api)).json()
    assert out["invite"] is None and invites.issued == []
    assert out["instructions"] == ("Llama a Tomás y dile la palabra. No la mandes por mensaje. "
                                   "Ya le pregunté por Telegram: solo tiene que responderla.")
    assert notifier.kinds() == ["verification_requested"]


def test_con_telegram_apagado_la_invitacion_es_null(api, invites):
    invites.disabled = True
    out = api.post("/destinations", body(api)).json()
    assert out["invite"] is None
    assert out["instructions"] == "Llama a Tomás y dile la palabra. No la mandes por mensaje."


def test_el_destino_nuevo_aparece_en_el_mandato_con_su_estado(api):
    d = pending(api)
    dests = family(api)["destinations"]
    assert [x["id"] for x in dests][-1] == d["id"]
    assert next(x for x in dests if x["id"] == d["id"])["verification"]["status"] == "pending_verification"
    seeded = next(x for x in dests if x["id"] != d["id"])
    assert seeded["verification"]["status"] == "verified"


def test_pago_propio_no_lleva_palabra(api, notifier):
    r = api.post("/destinations", {"kind": "biller", "address": "Luz Lima", "label": "Luz · Lima"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["destination"]["verification"]["status"] == "not_required"
    assert out["destination"]["beneficiary_id"] is None and out["invite"] is None
    assert out["instructions"] == "Es un pago tuyo: no necesita palabra secreta."
    assert notifier.calls == []
    assert out["destination"]["id"] in [d["id"] for d in api.get("/mandate").json()["own_destinations"]]


@pytest.mark.parametrize("over,expected", [
    ({"secret_word": None}, [("secret_word", "SECRET_REQUIRED")]),
    ({"secret_word": "abc"}, [("secret_word", "SECRET_TOO_WEAK")]),
    ({"secret_word": "tomás"}, [("secret_word", "SECRET_TOO_WEAK")]),
    ({"secret_word": "x" * 65}, [("secret_word", "SECRET_TOO_WEAK")]),
    ({"secret_shared_by_call": False}, [("secret_shared_by_call", "SHARED_BY_CALL_REQUIRED")]),
    ({"kind": "biller"}, [("kind", "KIND_NOT_ALLOWED")]),
    ({"kind": "own_goal"}, [("kind", "KIND_NOT_ALLOWED")]),
    ({"beneficiary_id": "no-existe"}, [("beneficiary_id", "UNKNOWN_BENEFICIARY")]),
    ({"replaces_destination_id": "no-existe"}, [("replaces_destination_id", "INVALID_REPLACEMENT")]),
])
def test_422_destination_invalid_para_familiares(api, over, expected):
    r = api.post("/destinations", body(api, **over))
    assert (r.status_code, r.json()["error"]["code"]) == (422, "DESTINATION_INVALID"), r.text
    assert codes(r) == expected
    assert len(family(api)["destinations"]) == 1       # no se creó nada


def test_422_biller_con_palabra_o_familiar_sin_beneficiario(api):
    r = api.post("/destinations", {"kind": "biller", "address": "Luz", "label": "x", "secret_word": WORD})
    assert (r.status_code, codes(r)) == (422, [("secret_word", "SECRET_NOT_ALLOWED")])
    r = api.post("/destinations", {"kind": "bank_account", "address": NEW_ACCOUNT, "label": "x"})
    assert (r.status_code, codes(r)) == (422, [("kind", "KIND_NOT_ALLOWED")])


def test_los_errores_se_acumulan(api):
    r = api.post("/destinations", body(api, secret_word="abc", secret_shared_by_call=False))
    assert set(codes(r)) == {("secret_word", "SECRET_TOO_WEAK"), ("secret_shared_by_call", "SHARED_BY_CALL_REQUIRED")}


@pytest.mark.parametrize("over", [{"kind": "cripto"}, {"address": "   "}, {"label": ""}, {"extra": 1},
                                  {"secret_shared_by_call": "si"}])
def test_422_de_forma_es_validation_error(api, over):
    r = api.post("/destinations", body(api, **over))
    assert (r.status_code, r.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_409_destination_exists_si_la_cuenta_vigente_ya_esta(api):
    pending(api)
    r = api.post("/destinations", body(api, address="0170 0000 0000 0099 8877 66", label="otra"))
    assert (r.status_code, r.json()["error"]["code"]) == (409, "DESTINATION_EXISTS")


def test_cambiar_una_cuenta_crea_un_destino_nuevo_que_reemplaza_al_anterior(api):
    old = family(api)["destinations"][0]
    new = pending(api, replaces_destination_id=old["id"])
    assert new["replaces_destination_id"] == old["id"]
    assert [d["id"] for d in family(api)["destinations"]] == [new["id"]]     # solo la vigente


def test_el_reemplazo_de_otro_beneficiario_o_ya_reemplazado_se_rechaza(api):
    graciela = family(api, "Graciela")["destinations"][0]
    r = api.post("/destinations", body(api, replaces_destination_id=graciela["id"]))
    assert codes(r) == [("replaces_destination_id", "INVALID_REPLACEMENT")]
    old = family(api)["destinations"][0]
    pending(api, replaces_destination_id=old["id"])
    r = api.post("/destinations", body(api, replaces_destination_id=old["id"], address="0170000000000011112222"))
    assert codes(r) == [("replaces_destination_id", "INVALID_REPLACEMENT")]


# ---------------------------------------------------------------- nueva ronda
def test_nueva_ronda_sobre_una_cuenta_retenida_la_devuelve_a_pendiente(api, notifier):
    d = pending(api)
    for i in range(3):
        r = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": f"mal{i}"})
    assert (r.json()["result"], r.json()["destination"]["verification"]["status"]) == ("held", "held")
    assert r.json()["destination"]["verification"]["held_reason"] == "too_many_attempts"
    notifier.calls.clear()
    r = api.post(f"/destinations/{d['id']}/secret", {"secret_word": "Naranja dulce", "secret_shared_by_call": True})
    assert r.status_code == 200, r.text
    v = r.json()["destination"]["verification"]
    assert (v["status"], v["failed_attempts_24h"], v["held_reason"]) == ("pending_verification", 0, None)
    assert r.json()["invite"] is not None and r.json()["instructions"].startswith("Llama a Tomás")
    assert notifier.kinds() == ["verification_requested"]
    ok = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": "NARANJA dulce"}).json()
    assert ok["result"] == "verified"


def test_secret_sobre_una_cuenta_verificada_es_409(api):
    seeded = family(api)["destinations"][0]
    r = api.post(f"/destinations/{seeded['id']}/secret", {"secret_word": WORD, "secret_shared_by_call": True})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "DESTINATION_ALREADY_VERIFIED")


def test_secret_sobre_un_pago_propio_es_422_secret_not_allowed(api):
    own = api.get("/mandate").json()["own_destinations"][0]
    r = api.post(f"/destinations/{own['id']}/secret", {"secret_word": WORD, "secret_shared_by_call": True})
    assert (r.status_code, r.json()["error"]["code"]) == (422, "DESTINATION_INVALID")
    assert codes(r) == [("secret_word", "SECRET_NOT_ALLOWED")]


def test_secret_exige_llamada_y_palabra_valida(api):
    d = pending(api)
    r = api.post(f"/destinations/{d['id']}/secret", {"secret_word": WORD, "secret_shared_by_call": False})
    assert codes(r) == [("secret_shared_by_call", "SHARED_BY_CALL_REQUIRED")]
    r = api.post(f"/destinations/{d['id']}/secret", {"secret_word": "ab", "secret_shared_by_call": True})
    assert codes(r) == [("secret_word", "SECRET_TOO_WEAK")]


def test_secret_sobre_una_cuenta_reemplazada_o_inexistente_es_404(api):
    old = family(api)["destinations"][0]
    pending(api, replaces_destination_id=old["id"])
    for did in (old["id"], "no-existe"):
        r = api.post(f"/destinations/{did}/secret", {"secret_word": WORD, "secret_shared_by_call": True})
        assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")


# ---------------------------------------------------------------- /demo/beneficiary-reply
def test_respuesta_correcta_confirma_la_cuenta(api, notifier):
    d = pending(api)
    notifier.calls.clear()
    r = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": "mandarina"})
    assert r.status_code == 200, r.text
    assert r.json()["result"] == "verified"
    assert r.json()["destination"]["verification"]["status"] == "verified"
    assert notifier.kinds() == ["verification_changed"]


def test_respuesta_incorrecta_cuenta_el_fallo_y_al_tercero_retiene(api):
    d = pending(api)
    got = []
    for i in range(3):
        r = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": f"mal{i}"})
        got.append((r.json()["result"], r.json()["destination"]["verification"]["failed_attempts_24h"]))
    assert got == [("mismatch", 1), ("mismatch", 2), ("held", 3)]
    again = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": WORD}).json()
    assert (again["result"], again["destination"]["verification"]["status"]) == ("ignored", "held")


def test_respuesta_sobre_cuenta_ya_verificada_se_ignora(api):
    seeded = family(api)["destinations"][0]
    r = api.post("/demo/beneficiary-reply", {"destination_id": seeded["id"], "word": WORD})
    assert (r.status_code, r.json()["result"]) == (200, "ignored")


def test_demo_reply_da_404_fuera_del_proveedor_simulado(api):
    d = pending(api)
    api.app.state.container.reader = SimpleNamespace(provider="mcp")
    r = api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": WORD})
    assert (r.status_code, r.json()["error"]["code"]) == (404, "NOT_FOUND")


def test_demo_reply_con_destino_inexistente_es_404_y_comparte_el_cupo_demo(api):
    r = api.post("/demo/beneficiary-reply", {"destination_id": "no-existe", "word": WORD})
    assert r.status_code == 404
    seeded = family(api)["destinations"][0]
    statuses = [api.post("/demo/beneficiary-reply", {"destination_id": seeded["id"], "word": WORD}).status_code
                for _ in range(30)]
    assert statuses[-1] == 429 and statuses[0] == 200


# ---------------------------------------------------------------- seguridad
@pytest.mark.parametrize("path,payload", [
    ("/beneficiaries", {"display_name": "x", "relationship": "y"}),
    ("/destinations", {"kind": "biller", "address": "luz", "label": "Luz"}),
    ("/destinations/x/secret", {"secret_word": WORD, "secret_shared_by_call": True}),
    ("/demo/beneficiary-reply", {"destination_id": "x", "word": WORD}),
])
def test_sin_sesion_401_y_sin_csrf_o_origen_403(api, path, payload):
    with TestClient(api.app, base_url=ORIGIN) as anon:
        r = anon.post(f"/api/v1{path}", json=payload, headers={"Origin": ORIGIN})
        assert (r.status_code, r.json()["error"]["code"]) == (401, "NO_SESSION")
    r = api.client.post(f"/api/v1{path}", json=payload, headers={"Origin": ORIGIN})
    assert (r.status_code, r.json()["error"]["code"]) == (403, "CSRF_FAILED")
    r = api.client.post(f"/api/v1{path}", json=payload,
                        headers={"Origin": "https://evil.example", "X-CSRF-Token": api.csrf})
    assert r.status_code == 403


def test_un_espacio_no_toca_los_destinos_de_otro(api):
    d = pending(api)
    benef = family(api)["id"]
    with TestClient(api.app, base_url=ORIGIN) as other_client:
        other = Api(other_client)
        other.login()
        for path, payload in ((f"/destinations/{d['id']}/secret", {"secret_word": WORD, "secret_shared_by_call": True}),
                              ("/demo/beneficiary-reply", {"destination_id": d["id"], "word": WORD})):
            assert other.post(path, payload).status_code == 404
        r = other.post("/destinations", body(other, beneficiary_id=benef))
        assert codes(r) == [("beneficiary_id", "UNKNOWN_BENEFICIARY")]
        r = other.post("/destinations", body(other, replaces_destination_id=d["id"]))
        assert codes(r) == [("replaces_destination_id", "INVALID_REPLACEMENT")]
    assert family(api)["destinations"][-1]["verification"]["status"] == "pending_verification"


def test_la_palabra_no_aparece_en_logs_ni_en_ninguna_respuesta(api, caplog):
    caplog.set_level(logging.DEBUG)
    word = "Zanahoria-Violeta"
    seen = []
    r = api.post("/destinations", body(api, secret_word=word))
    seen.append(r.text)
    d = r.json()["destination"]
    seen.append(api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": "otra-cosa-rara"}).text)
    seen.append(api.post("/demo/beneficiary-reply", {"destination_id": d["id"], "word": word}).text)
    seen.append(api.post("/destinations", body(api, secret_word=word, secret_shared_by_call="si")).text)   # 422 de forma
    seen.append(api.post(f"/destinations/{d['id']}/secret", {"secret_word": word, "secret_shared_by_call": True}).text)
    seen.append(api.get("/mandate").text)
    blob = (" ".join(seen) + caplog.text).lower()
    assert "zanahoria" not in blob and "otra-cosa-rara" not in blob


# ---------------------------------------------------------------- firmar con cuentas pendientes o reemplazadas
def test_el_plan_se_firma_con_una_cuenta_pendiente_o_reemplazada(api):
    """El bloqueo es al enviar (política), no al firmar: Lucía firma mientras su familiar confirma."""
    old = family(api)["destinations"][0]
    new = pending(api, replaces_destination_id=old["id"])
    view = api.get("/mandate").json()["mandate"]
    rules = view["rules"]
    tomas = family(api)["id"]
    for sup in rules["support"]:
        if sup["beneficiary_id"] == tomas:
            sup["destination_id"] = new["id"]
    r = api.post("/mandate", {"base_version": view["version"], "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 200, r.text
    for sup in rules["support"]:
        if sup["beneficiary_id"] == tomas:
            sup["destination_id"] = old["id"]                      # la reemplazada también se acepta
    r = api.post("/mandate", {"base_version": r.json()["version"], "rules": rules, "acknowledged_warnings": []})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- pentest 2026-11-28 · B-2 (palabras triviales)
@pytest.mark.parametrize("word", ["1234", "0000", "abcd", "hola"])
def test_el_alta_rechaza_palabras_secretas_triviales(api, word):
    r = api.post("/destinations", body(api, secret_word=word))
    assert (r.status_code, codes(r)) == (422, [("secret_word", "SECRET_TOO_WEAK")])
