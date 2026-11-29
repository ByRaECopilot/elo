"""Borrado de cuenta: DELETE /api/v1/account saca todo el espacio de TODOS los archivos y no toca a nadie más."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import replace
from datetime import date

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.bag.store import RunRecord
from apoyo.ledger import expected_fingerprint, schema_fingerprint, tables_missing_append_only
from apoyo.onboarding.model import OnboardingDraft
from apoyo.transfers.store import TransferStore
from apoyo.vault_moves.store import MovesStore

from .conftest import ORIGIN
from .helpers import LUCIA_DICT
from .test_f17_auth import FakeIdentity, as_api, login, tok

BODY = {"confirm": "BORRAR"}
PREVIEW = {"amount_minor": 100, "address": "x", "address_type": "tag", "transaction_id": "tx",
           "expires_at": "2026-11-28T16:00:00.000Z", "quote": {}}


@pytest.fixture
def ident():
    return FakeIdentity()


@pytest.fixture
def world(settings, clock, prices, ident, tmp_path):
    """App con todos los archivos auxiliares en disco (vínculo belo, dinero real, órdenes)."""
    moves, transfers = str(tmp_path / "moves.sqlite"), str(tmp_path / "transfers.sqlite")
    MovesStore(moves).close()
    TransferStore(transfers)
    s = replace(settings, belo_token_key=Fernet.generate_key().decode(), belo_link_db_path=str(tmp_path / "link.sqlite"),
                belo_moves_db_path=moves, orders_transfer_db_path=transfers)
    app = create_app(s, clock=clock, prices=prices, id_verifier=ident)
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, app.state.container


def delete(api, body=BODY):
    return api.client.request("DELETE", "/api/v1/account", json=body,
                              headers={"Origin": ORIGIN, "X-CSRF-Token": api.csrf or ""})


def fill(c, api, space_id, now):
    """Deja rastro de la persona en cada archivo: plan, contactos, cobro, vínculo de belo, dinero real, órdenes, bolsa, avisos."""
    ben = api.post("/beneficiaries", {"display_name": "Graciela", "relationship": "mamá"}).json()
    sup = api.post("/destinations", {"kind": "bank_account", "address": "0170000000000012345678", "label": "Graciela",
                                     "beneficiary_id": ben["id"], "secret_word": "mandarina",
                                     "secret_shared_by_call": True}).json()
    rent = api.post("/destinations", {"kind": "biller", "address": "alquiler", "label": "Alquiler"}).json()
    rules = {**LUCIA_DICT,
             "obligations": [{**LUCIA_DICT["obligations"][0], "destination_id": rent["destination"]["id"]}],
             "support": [{**LUCIA_DICT["support"][0], "beneficiary_id": ben["id"],
                          "destination_id": sup["destination"]["id"]}]}
    assert api.post("/mandate", {"base_version": 0, "rules": rules, "acknowledged_warnings": []}).status_code == 200
    assert api.collect().status_code == 200
    assert api.post("/demo/cut", {"in_seconds": 10}).status_code == 200
    c.clock.advance(seconds=10)
    asyncio.run(api.client.app.state.scheduler.tick())
    assert api.get("/cuts").json()["cuts"]
    assert api.post("/pause", {"paused": True}).status_code == 200
    c.belo_link.store.save_tokens(space_id, {"access_token": "SECRETO", "refresh_token": "R"}, now)
    c.belo_link.store.set_email_hash(space_id, "h" * 64, now)
    acc = c.account
    acc.proposals._conn.execute("INSERT INTO belo_proposal_cut VALUES(?,?,?)", (f"cut-{space_id}", space_id, "t"))
    store = acc.moves_stores[0]
    store.save_link(space_id, "enc", "scope", now)
    pin = store.add_pin(space_id, "v1", "USDT", "Alcancía", "sess", now)
    move = store.insert_move(space_id=space_id, source_intent_id=f"i-{space_id}", pinned_vault_id=pin,
                             source_amount_minor=10, amount_minor=10, currency="USDT", first_time=True,
                             proposal_sha256="x", policy_version="v", now=now, expires_at=now)
    verdict = store.insert_verdict(move_id=move, stage="proposal", outcome="allowed", primary_code="OK", codes=("OK",),
                                   state={}, now=now)
    store.insert_decision(move_id=move, decision="rejected", decided_by="user", session_id="sess",
                          proposal_sha256="x", now=now)
    store.insert_start(move_id=move, space_id=space_id, verdict_id=verdict, idempotency_key=f"k-{space_id}", now=now)
    store.add_event(move, "initiate_result", now=now, provider_status="failed")
    store.add_pause(space_id, True, "operator", now)
    acc.transfer_store.append(f"o-{space_id}", space_id, "previewed", PREVIEW, now)
    acc.bag_store.set_paused(space_id, True, now)
    acc.bag_store.add_run(RunRecord(f"run-{space_id}", space_id, "2026-11-28", "t", "none", "r", "moderate", 5, 0, None,
                                    None, None, None, None, None, None, None, False, False, True, "txt"))
    acc.shortfall_store.set_expected(space_id, "Cliente", date(2026, 12, 1), now)
    acc.shortfall_store.mark_sent(space_id, "k", now)
    acc.onboarding.put(space_id, 0, OnboardingDraft(), True, now)


def _conn(store):
    return getattr(store, "conn", None) or store._conn


def rows_of(c, space_id) -> dict[str, int]:
    """Filas con ese espacio en cada tabla de cada archivo (toda tabla con `space_id`; `spaces` por `id`)."""
    acc = c.account
    out: dict[str, int] = {}
    conns = {"ledger": c.ledger.conn, "link": acc.link_store.conn, "sim": acc.sim.conn,
             "moves": acc.moves_stores[0].conn, "transfers": acc.transfer_store.conn, "bag": acc.bag_store._conn,
             "shortfall": acc.shortfall_store._conn, "onboarding": acc.onboarding._conn}
    for name, conn in conns.items():
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
            key = "space_id" if "space_id" in cols else "id" if (name, t) == ("ledger", "spaces") else None
            if key:
                out[f"{name}.{t}"] = conn.execute(f'SELECT COUNT(*) FROM "{t}" WHERE {key}=?', (space_id,)).fetchone()[0]
    return out


def totals(c) -> dict[str, int]:
    """Filas totales de las tablas SIN `space_id` (cuelgan de otra): ahí el rastro de una cuenta se mide por diferencia."""
    acc = c.account
    conns = {"ledger": c.ledger.conn, "moves": acc.moves_stores[0].conn, "bag": acc.bag_store._conn}
    out: dict[str, int] = {}
    for name, conn in conns.items():
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for t in tables:
            if "space_id" not in [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')] and (name, t) != ("ledger", "spaces"):
                out[f"{name}.{t}"] = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
    return out


def test_borra_todo_el_espacio_y_solo_ese(world):
    client, c = world
    now = c.clock()
    a = as_api(client, login(client, tok("uid-a", "Ana", "a@x.com")).json())
    sa = a.get("/session").json()["space_id"]
    t0 = totals(c)
    fill(c, a, sa, now)
    t_a = totals(c)
    client.cookies.clear()
    b = as_api(client, login(client, tok("uid-b", "Beto", "b@x.com")).json())
    sb = b.get("/session").json()["space_id"]
    fill(c, b, sb, now)
    t_ab = totals(c)
    only_a = {k: t_a[k] - t0[k] for k in t_a}
    for t in ("ledger.policy_verdicts", "ledger.approval_requests", "ledger.execution_starts", "ledger.cut_incomes",
              "moves.vault_move_events", "moves.vault_move_starts", "bag.bag_reports"):
        assert only_a.get(t, 0) >= 0, t
    assert only_a["ledger.policy_verdicts"] >= 1 and only_a["moves.vault_move_events"] == 1

    before_a, before_b = rows_of(c, sa), rows_of(c, sb)
    assert before_a == before_b and sum(before_a.values()) > 40, before_a
    for t in ("ledger.spaces", "ledger.intents", "ledger.mandate_versions", "ledger.destinations", "link.belo_link",
              "link.belo_paste_identity", "moves.write_link", "moves.vault_moves",
              "transfers.transfer_events", "bag.bag_runs", "bag.bag_state", "shortfall.expected_collection",
              "shortfall.shortfall_notice_sent", "onboarding.onboarding_drafts", "ledger.sessions"):
        assert before_a[t] >= 1, t

    cookie_b = dict(client.cookies)
    client.cookies.clear()
    a2 = as_api(client, login(client, tok("uid-a", "Ana", "a@x.com")).json())
    assert a2.get("/session").json()["space_id"] == sa
    r = delete(a2)
    assert r.status_code == 200 and r.json() == {"deleted": True}
    assert "Max-Age=0" in r.headers["set-cookie"]

    assert sum(rows_of(c, sa).values()) == 0, {k: v for k, v in rows_of(c, sa).items() if v}
    assert rows_of(c, sb) == before_b                                   # el otro espacio, intacto
    assert totals(c) == {k: t_ab[k] - only_a[k] for k in t_ab}          # y las tablas hijas, sin rastro de A
    assert a2.get("/state").status_code == 401                           # la sesión murió con la cuenta
    assert not tables_missing_append_only(c.ledger.conn)                # los candados volvieron
    assert schema_fingerprint(c.ledger.conn) == expected_fingerprint()
    for store in (c.account.moves_stores[0], c.account.transfer_store, c.account.bag_store):
        assert _conn(store).execute("SELECT COUNT(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0] >= 1
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        c.ledger.conn.execute("DELETE FROM spaces WHERE id=?", (sb,))

    client.cookies.clear()
    client.cookies.update(cookie_b)
    assert b.get("/state").status_code == 200
    client.cookies.clear()                                               # la misma persona puede volver: espacio nuevo
    again = login(client, tok("uid-a", "Ana", "a@x.com")).json()
    assert again["created"] is True and again["space_id"] != sa


def test_la_demo_no_se_puede_borrar(api):
    r = delete(api)
    assert r.status_code == 403 and r.json()["error"]["code"] == "DEMO_NOT_DELETABLE"


@pytest.mark.parametrize("body", [{}, {"confirm": "borrar"}, {"confirm": "BORRAR", "x": 1}, {"confirm": True}])
def test_sin_la_palabra_exacta_no_se_borra_nada(world, body):
    client, c = world
    a = as_api(client, login(client, tok()).json())
    sid = a.get("/session").json()["space_id"]
    assert delete(a, body).status_code == 422
    assert c.ledger.space(sid) is not None


def test_exige_sesion_origen_y_csrf(world):
    client, c = world
    assert client.request("DELETE", "/api/v1/account", json=BODY, headers={"Origin": ORIGIN}).status_code == 401
    a = as_api(client, login(client, tok()).json())
    sid = a.get("/session").json()["space_id"]
    assert client.request("DELETE", "/api/v1/account", json=BODY, headers={"Origin": ORIGIN}).status_code == 403
    assert client.request("DELETE", "/api/v1/account", json=BODY,
                          headers={"Origin": "https://evil.example", "X-CSRF-Token": a.csrf}).status_code == 403
    assert c.ledger.space(sid) is not None


def test_con_dinero_en_vuelo_se_rechaza_y_no_se_borra_nada(world):
    client, c = world
    now = c.clock()
    a = as_api(client, login(client, tok()).json())
    sid = a.get("/session").json()["space_id"]
    fill(c, a, sid, now)
    ts = c.account.transfer_store
    ts.append("o-open", sid, "previewed", PREVIEW, now)
    ts.append("o-open", sid, "confirm_started", {}, now)
    before = rows_of(c, sid)
    r = delete(a)
    assert r.status_code == 409 and r.json()["error"]["code"] == "MONEY_IN_FLIGHT"
    assert r.json()["error"]["details"] == [{"path": "account", "code": "TRANSFER_OPEN"}]
    assert rows_of(c, sid) == before
    ts.append("o-open", sid, "closed", {"outcome": "succeeded", "code": None}, now)       # belo cerró: ya se puede
    assert delete(a).status_code == 200
    assert sum(rows_of(c, sid).values()) == 0


def test_un_fallo_en_el_registro_lo_revierte_entero_y_se_puede_repetir(world, monkeypatch):
    client, c = world
    a = as_api(client, login(client, tok()).json())
    sid = a.get("/session").json()["space_id"]
    fill(c, a, sid, c.clock())
    before = {k: v for k, v in rows_of(c, sid).items() if k.startswith("ledger.")}
    import apoyo.ledger.erase as erase
    real = erase._deletes
    # sin borrar las versiones del plan queda una FK colgante: el COMMIT falla y se revierte TODO, también el DDL
    monkeypatch.setattr(erase, "_deletes", lambda s: [d for d in real(s) if d[0] != "mandate_versions"])
    with pytest.raises(sqlite3.IntegrityError):
        erase.erase_space(c.ledger, sid)
    monkeypatch.setattr(erase, "_deletes", real)
    assert not tables_missing_append_only(c.ledger.conn)
    assert {k: v for k, v in rows_of(c, sid).items() if k.startswith("ledger.")} == before
    assert delete(a).status_code == 200
    assert sum(rows_of(c, sid).values()) == 0


def test_un_movimiento_a_alcancia_sin_cerrar_tambien_bloquea(world):
    client, c = world
    a = as_api(client, login(client, tok()).json())
    sid = a.get("/session").json()["space_id"]
    c.account.vault_in_flight = lambda space_id, now: space_id == sid
    r = delete(a)
    assert r.status_code == 409
    assert r.json()["error"]["details"] == [{"path": "account", "code": "VAULT_MOVE_OPEN"}]
    assert c.ledger.space(sid) is not None
