"""F-14: el registro soporta acceso concurrente (endpoints en threadpool + scheduler) sin errores de sqlite."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from apoyo.app import create_app
from apoyo.ledger import Ledger, new_id

from .conftest import ORIGIN


def test_ledger_concurrent_reads_writes_and_nested_tx(tmp_path):
    L = Ledger(str(tmp_path / "c.sqlite"))
    now = __import__("datetime").datetime(2026, 11, 28, 15, tzinfo=__import__("datetime").UTC)
    sid = L.create_space(kind="demo", provider="simulated", persona_key="lucia", timezone="America/Lima",
                         ip_hash=None, now=now)
    errors: list[BaseException] = []
    N, M = 16, 60

    def worker(i: int) -> None:
        try:
            for j in range(M):
                assert L.space(sid)["id"] == sid
                L.active_space_ids(now)
                if j % 3 == 0:
                    with L.tx():
                        with L.tx():                                  # anidada: el candado es reentrante
                            L.create_session(sid_hash=new_id(), space_id=sid, csrf_hash="x", now=now, expires=now)
                        L.beneficiaries(sid)
                else:
                    L.add_pause(sid, bool(j % 2), None, now)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(N)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert L.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == N * (M // 3)
    L.close()


def test_api_parallel_gets_zero_errors(settings, prices):
    app = create_app(settings, prices=prices)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/v1/session", headers={"Origin": ORIGIN}).status_code == 200
        paths = ["/api/v1/summary", "/api/v1/period", "/api/v1/state", "/api/v1/feed"]

        def hit(i: int) -> int:
            return client.get(paths[i % 4]).status_code

        with ThreadPoolExecutor(max_workers=30) as pool:
            codes = list(pool.map(hit, range(600)))
    assert set(codes) == {200}


def test_unexpected_error_uses_contract_format_without_leaking(settings, prices):
    app = create_app(settings, prices=prices)

    @app.get("/api/v1/_boom")
    def boom():
        raise RuntimeError("secreto-interno /ruta/interna")

    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        r = client.get("/api/v1/_boom")
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "secreto-interno" not in r.text and "Traceback" not in r.text


def test_period_start_existe_desde_el_inicio(api, app, clock):
    """D4: sin cortes el período empieza en el inicio del mes o la firma del plan (lo posterior); luego, el último corte."""
    from .conftest import demo_cut

    p = api.get("/period").json()
    assert p["last_cut_at"] is None
    signed = api.get("/mandate").json()["mandate"]["signed_at"]
    assert p["period_start"] == max("2026-11-01T05:00:00.000Z", signed)      # 1-nov 00:00 en Lima = 05:00 UTC
    api.two_collections()
    demo_cut(api, app, clock)
    p = api.get("/period").json()
    assert p["period_start"] == p["last_cut_at"]


def test_limite_de_sesiones_por_ip_para_eventos(monkeypatch):
    from apoyo.config import Settings

    assert Settings().session_rate_per_hour == 300
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SESSION_RATE_PER_HOUR", "500")
    assert Settings.from_env().session_rate_per_hour == 500


def test_simulated_belo_concurrent_access(tmp_path):
    """El proveedor simulado comparte una conexión entre hilos: cobros, pagos, tarjeta y lecturas a la vez, sin errores
    y sin perder ni duplicar dinero (misma idempotency_key => un solo movimiento)."""
    import asyncio
    from datetime import UTC, datetime

    from apoyo.belo.port import DestinationRef, Payment
    from apoyo.belo.simulated import SimulatedBelo

    belo = SimulatedBelo(str(tmp_path / "sim.sqlite"))
    asyncio.run(belo.seed_space("s1", "owner"))
    dest = DestinationRef("bill", "x", "Luz")
    pay = Payment(100, "USD", 100, "USD", None, 50)
    N, M = 12, 25
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        async def go() -> None:
            for j in range(M):
                await belo.inject_income("s1", 1000, "USD", f"c-{i}-{j}")
                await belo.inject_income("s1", 1000, "USD", f"c-{i}-{j}")          # repetido: idempotente
                await belo.pay_bill("s1", destination=dest, payment=pay, reference="r", idempotency_key=f"p-{i}-{j}")
                await belo.pay_bill("s1", destination=dest, payment=pay, reference="r", idempotency_key="compartida")
                await belo.get_balances("s1")
                await belo.list_movements("s1", datetime(2020, 1, 1, tzinfo=UTC))
        try:
            asyncio.run(go())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(N)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    main = next(b for b in asyncio.run(belo.get_balances("s1")) if b.pocket == "main")
    # ingresos: N*M*1000; pagos: N*M*100 + 1 compartida (100)
    assert main.amount_minor == N * M * 1000 - (N * M + 1) * 100
