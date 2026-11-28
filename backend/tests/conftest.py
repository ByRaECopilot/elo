from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.config import Settings
from apoyo.prices import FixedPriceFeed

ORIGIN = "http://testserver"


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 28, 15, 0, 0, tzinfo=UTC)      # sáb 28-nov 10:00 en Lima

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(app_env="dev", cookie_secure=False, public_origins=(ORIGIN,),
                    db_path=str(tmp_path / "apoyo.sqlite"), sim_db_path=str(tmp_path / "sim.sqlite"),
                    kill_switch_file=str(tmp_path / "KILL_SWITCH"), scheduler_enabled=False, llm_enabled=False,
                    session_salt="test-salt")


@pytest.fixture
def prices() -> FixedPriceFeed:
    return FixedPriceFeed(ars=Decimal("1750"))


class Api:
    """Cliente con sesión: añade Origin y CSRF a cada POST."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.csrf: str | None = None

    def login(self) -> dict:
        r = self.client.post("/api/v1/session", headers={"Origin": ORIGIN})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return r.json()

    def get(self, path, **kw):
        return self.client.get(f"/api/v1{path}", **kw)

    def post(self, path, json=None, **kw):
        headers = {"Origin": ORIGIN, "X-CSRF-Token": self.csrf or ""}
        return self.client.post(f"/api/v1{path}", json=json, headers=headers, **kw)

    def collect(self, payer="us_client", crid="c1", amount=None):
        body = {"payer": payer, "client_request_id": crid}
        if amount is not None:
            body["amount_minor"] = amount
        return self.post("/demo/collection", body)

    def two_collections(self):
        """Los dos cobros del guion: USD 1.200 de un cliente de EE. UU. y USD 800 de un proyecto freelance."""
        self.collect("us_client", "c1")
        return self.collect("freelance_project", "c2")


@pytest.fixture
def app(settings, clock, prices):
    return create_app(settings, clock=clock, prices=prices)


def run_scheduler(app) -> int:
    """Una vuelta del scheduler fuera del servidor (el de los tests no corre solo)."""
    return asyncio.run(app.state.scheduler.tick())


def demo_cut(api, app, clock, seconds=10):
    """«Simular corte en N», el reloj llega a su hora y el scheduler corre el corte. Devuelve el `CutRun` registrado."""
    r = api.post("/demo/cut", {"in_seconds": seconds})
    assert r.status_code == 200, r.text
    clock.advance(seconds=seconds)
    run_scheduler(app)
    cuts = api.get("/cuts").json()["cuts"]
    return api.get(f"/cuts/{cuts[0]['id']}").json()


@pytest.fixture
def api(app):
    with TestClient(app, base_url=ORIGIN) as client:
        a = Api(client)
        a.login()
        yield a

