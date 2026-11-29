"""F-33 · El umbral de confirmación solo se puede cambiar una vez cada 24 horas (anti-secuestro).

La regla vive en el servidor, en la frontera de la firma (`POST /api/v1/mandate`), con el reloj inyectado."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from apoyo.api.mandate_checks import THRESHOLD_COOLDOWN, threshold_available_at
from apoyo.domain import iso

from .conftest import ORIGIN, Api
from .test_api_security import _rules_json
from .test_belo_link import belo_settings, connected, oauth, reader  # noqa: F401  (fixtures de `web`)
from .test_f17_auth import FakeIdentity  # noqa: F401
from .test_f32_onboarding import biller, ident, new_owner, put, web  # noqa: F401  (`web` y `ident` son fixtures)


@pytest.fixture
def settings(settings):
    """La sesión dura más que la espera: los tests avanzan el reloj 24 h sin que caduque la cookie."""
    return replace(settings, session_ttl_seconds=7 * 24 * 3600)


def sign(api, **over):
    version, rules = _rules_json(api, **over)
    return api.post("/mandate", {"base_version": version, "rules": rules, "acknowledged_warnings": []})


def threshold(api) -> int:
    return api.get("/mandate").json()["mandate"]["rules"]["approval_threshold_minor"]


def version(api) -> int:
    return api.get("/mandate").json()["mandate"]["version"]


def test_el_plan_sembrado_no_abre_espera_y_la_primera_firma_de_la_persona_fija_la_referencia(api, clock):
    assert api.get("/mandate").json()["threshold_change_available_at"] is None
    assert threshold(api) == 10_000
    first = sign(api, approval_threshold_minor=20_000)                  # el primer cambio del sembrado: permitido
    assert first.status_code == 200, first.text
    assert api.get("/mandate").json()["threshold_change_available_at"] == iso(clock() + THRESHOLD_COOLDOWN)


@pytest.mark.parametrize("nuevo", [30_000, 5_000], ids=["subir", "bajar"])
def test_cambiar_el_umbral_antes_de_24_horas_se_rechaza_subiendo_y_bajando(api, clock, nuevo):
    assert sign(api, approval_threshold_minor=20_000).status_code == 200
    signed_at = clock()
    clock.advance(hours=3)
    r = sign(api, approval_threshold_minor=nuevo)
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "THRESHOLD_COOLDOWN"
    assert err["details"] == [{"path": "approval_threshold_minor", "code": "THRESHOLD_COOLDOWN",
                               "available_at": iso(signed_at + timedelta(hours=24))}]
    assert "una vez cada 24 horas" in err["message"] and "dom 29-nov 10:00" in err["message"]     # hora de Lima
    assert (version(api), threshold(api)) == (2, 20_000)                 # no escribió nada


def test_a_las_24_horas_exactas_se_acepta_y_un_minuto_antes_no(api, clock):
    assert sign(api, approval_threshold_minor=20_000).status_code == 200
    clock.advance(hours=23, minutes=59)
    assert sign(api, approval_threshold_minor=30_000).status_code == 409
    clock.advance(minutes=1)
    r = sign(api, approval_threshold_minor=30_000)
    assert r.status_code == 200, r.text
    assert (version(api), threshold(api)) == (3, 30_000)
    assert api.get("/mandate").json()["threshold_change_available_at"] == iso(clock() + THRESHOLD_COOLDOWN)
    assert sign(api, approval_threshold_minor=5_000).status_code == 409   # el cambio nuevo reinicia la espera


def test_firmar_con_el_mismo_umbral_sigue_permitido_y_no_mueve_la_referencia(api, clock):
    assert sign(api, approval_threshold_minor=20_000).status_code == 200
    reference = api.get("/mandate").json()["threshold_change_available_at"]
    clock.advance(hours=5)
    r = sign(api, buffer_target_minor=25_000)                           # otra regla, mismo umbral
    assert r.status_code == 200, r.text
    assert version(api) == 3
    assert api.get("/mandate").json()["threshold_change_available_at"] == reference
    clock.advance(hours=19)                                              # 24 h desde el cambio de umbral, no desde la última firma
    assert sign(api, approval_threshold_minor=30_000).status_code == 200


def test_el_vencimiento_de_la_espera_la_quita_de_la_vista(api, clock):
    assert sign(api, approval_threshold_minor=20_000).status_code == 200
    clock.advance(hours=24)
    assert api.get("/mandate").json()["threshold_change_available_at"] is None


def test_reordenar_el_plan_sembrado_no_fija_el_umbral_y_el_primer_cambio_real_si(api, clock):
    reorder = sign(api, priority_order=["obligations", "buffer", "support", "savings"])        # mismo umbral que el sembrado
    assert reorder.status_code == 200, reorder.text
    assert api.get("/mandate").json()["threshold_change_available_at"] is None     # repetir el valor no abre espera
    assert sign(api, approval_threshold_minor=20_000).status_code == 200          # el primer cambio real se acepta
    assert api.get("/mandate").json()["threshold_change_available_at"] == iso(clock() + THRESHOLD_COOLDOWN)
    down = sign(api, approval_threshold_minor=10_000)                              # y bajarlo al instante, no
    assert down.status_code == 409 and down.json()["error"]["code"] == "THRESHOLD_COOLDOWN"
    assert (version(api), threshold(api)) == (3, 20_000)


def test_el_primer_plan_de_una_cuenta_nueva_se_firma_y_su_hora_es_la_referencia(web, clock):
    client, c = web
    api = new_owner(client)
    rows = [{"id": "p-1", "kind": "obligation", "beneficiary_id": None, "destination_id": biller(api),
             "amount_minor": 180_000, "currency": "PEN", "due_day": 5}]
    v = put(api, 0, income_goal_minor=200_000, approval_threshold_minor=10_000, payments=rows).json()
    assert v["can_sign"] is True
    assert api.get("/mandate").json()["threshold_change_available_at"] is None            # sin plan no hay espera
    r = api.post("/mandate", {"base_version": 0, "rules": v["rules_preview"], "acknowledged_warnings": []})
    assert r.status_code == 200, r.text
    mine = api.get("/mandate").json()
    assert mine["threshold_change_available_at"] == iso(clock() + THRESHOLD_COOLDOWN)
    clock.advance(hours=1)
    again = api.post("/mandate", {"base_version": 1, "acknowledged_warnings": [],
                                  "rules": {**mine["mandate"]["rules"], "approval_threshold_minor": 50_000}})
    assert again.status_code == 409 and again.json()["error"]["code"] == "THRESHOLD_COOLDOWN"
    clock.advance(hours=23)
    ok = api.post("/mandate", {"base_version": 1, "acknowledged_warnings": [],
                               "rules": {**mine["mandate"]["rules"], "approval_threshold_minor": 50_000}})
    assert ok.status_code == 200, ok.text


def test_la_regla_corre_con_el_reloj_del_servidor_y_es_por_espacio(api, clock, app):
    assert sign(api, approval_threshold_minor=20_000).status_code == 200
    sid = api.get("/session").json()["space_id"]
    L = app.state.container.ledger
    assert threshold_available_at(L, sid) == clock() + THRESHOLD_COOLDOWN
    with TestClient(app, base_url=ORIGIN) as other_client:
        other = Api(other_client)
        other.login()
        assert sign(other, approval_threshold_minor=30_000).status_code == 200      # el otro espacio no hereda la espera
