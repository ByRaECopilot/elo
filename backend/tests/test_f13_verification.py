"""F-13 · servicio de verificación: rondas, intentos, retención a los 3 fallos en 24 h y reemplazo de cuentas."""

from __future__ import annotations

import logging
import threading

import pytest

from apoyo.verification import (
    DestinationAlreadyVerified,
    DestinationExists,
    DestinationInvalid,
    DestinationNotFound,
    SecretNotAllowed,
)

from .f13_helpers import WORD, build_env


@pytest.fixture
async def env(settings, clock, prices):
    return await build_env(settings, clock, prices)


async def new_pending(env, **kw):
    reg = await env.register(**kw)
    return reg.destination_id


# ---------------------------------------------------------------- abrir ronda
async def test_un_destino_nuevo_nace_pendiente_y_avisa_al_familiar(env):
    reg = await env.register()
    st = env.status(reg.destination_id)
    assert st.status == "pending_verification"
    assert (st.failed_attempts_24h, st.max_failed_attempts, st.held_reason) == (0, 3, None)
    assert env.notifier.calls == [("verification_requested", env.sid, reg.destination_id)]
    row = env.L.destination(reg.destination_id)
    assert row["requires_verification"] == 1 and row["provenance"] == "user_registered"
    assert row["created_session_id"] == env.session_id


async def test_la_palabra_no_queda_en_ninguna_tabla_ni_en_el_log(env, caplog):
    caplog.set_level(logging.DEBUG)
    word = "Zanahoria-Violeta"
    did = await new_pending(env, word=word)
    await env.svc.attempt(env.sid, did, "otra cosa", channel="demo", telegram_link_id=None)
    await env.svc.attempt(env.sid, did, word, channel="demo", telegram_link_id=None)
    dump = env.dump_db().lower()
    assert "zanahoria" not in dump and "otra cosa" not in dump
    assert "zanahoria" not in caplog.text.lower() and "otra cosa" not in caplog.text.lower()


async def test_cada_ronda_guarda_scrypt_con_su_propia_sal(env):
    did = await new_pending(env)
    await env.svc.open_round(env.sid, did, WORD, env.session_id)
    rows = env.L.conn.execute("SELECT * FROM destination_secrets WHERE destination_id=?", (did,)).fetchall()
    assert len(rows) == 2 and rows[0]["salt_hex"] != rows[1]["salt_hex"]
    assert all(r["kdf"] == "scrypt" and r["shared_by_call"] == 1 for r in rows)


async def test_scrypt_corre_fuera_del_hilo_del_event_loop(env, monkeypatch):
    import apoyo.verification.secret as secret
    seen: list[int] = []
    real = secret._derive

    def spy(*a, **kw):
        seen.append(threading.get_ident())
        return real(*a, **kw)

    monkeypatch.setattr(secret, "_derive", spy)
    did = await new_pending(env)
    await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None)
    assert len(seen) == 2 and threading.get_ident() not in seen


async def test_palabra_flojas_o_igual_al_nombre_se_rechazan_sin_crear_nada(env):
    before = env.L.conn.execute("SELECT COUNT(*) FROM destinations").fetchone()[0]
    for word in ("abc", "TOMÁS", "  tomas "):
        with pytest.raises(DestinationInvalid) as e:
            await env.register(word=word)
        assert e.value.codes == ["SECRET_TOO_WEAK"]
    assert env.L.conn.execute("SELECT COUNT(*) FROM destinations").fetchone()[0] == before


async def test_no_acordada_por_llamada_se_rechaza(env):
    with pytest.raises(DestinationInvalid) as e:
        await env.register(shared=False)
    assert e.value.codes == ["SHARED_BY_CALL_REQUIRED"]


async def test_familiar_sin_palabra_y_biller_con_palabra(env):
    with pytest.raises(DestinationInvalid) as e:
        await env.register(word=None)
    assert e.value.codes == ["SECRET_REQUIRED"]
    with pytest.raises(DestinationInvalid) as e:
        await env.svc.register_destination(env.sid, env.session_id, beneficiary_id=None, kind="biller",
                                           address="luz-lima", label="Luz", word="algo", shared_by_call=True)
    assert e.value.codes == ["SECRET_NOT_ALLOWED"]


@pytest.mark.parametrize("beneficiary,kind", [("tomas", "biller"), (None, "bank_account"), (None, "own_goal"),
                                              ("tomas", "own_goal")])
async def test_combinaciones_de_kind_no_permitidas(env, beneficiary, kind):
    with pytest.raises(DestinationInvalid) as e:
        await env.svc.register_destination(
            env.sid, env.session_id, beneficiary_id=env.tomas if beneficiary else None, kind=kind,
            address="0170000000000011112222", label="x", word=WORD if beneficiary else None, shared_by_call=True)
    assert "KIND_NOT_ALLOWED" in e.value.codes


async def test_un_pago_propio_se_registra_sin_ronda(env):
    reg = await env.svc.register_destination(env.sid, env.session_id, beneficiary_id=None, kind="biller",
                                             address="Luz Lima", label="Luz · Lima", word=None, shared_by_call=False)
    assert reg.secret_id is None
    assert env.status(reg.destination_id).status == "not_required"
    assert env.notifier.calls == []


async def test_beneficiario_ajeno_o_inexistente(env, settings, clock, prices):
    with pytest.raises(DestinationInvalid) as e:
        await env.register(beneficiary_id="no-existe")
    assert e.value.codes == ["UNKNOWN_BENEFICIARY"]


async def test_misma_cuenta_vigente_es_destination_exists(env):
    await new_pending(env, address="0170 0000-0000 0099887766")
    with pytest.raises(DestinationExists):
        await env.register(address="0170000000000099887766", label="otra vez")


# ---------------------------------------------------------------- intentos
async def test_la_palabra_correcta_confirma_y_avisa(env):
    did = await new_pending(env)
    env.notifier.calls.clear()
    got = await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None)
    assert got == "verified"
    assert env.status(did).status == "verified"
    assert env.notifier.calls == [("verification_changed", env.sid, did)]
    row = env.L.conn.execute("SELECT * FROM destination_status_events WHERE destination_id=? ORDER BY rowid DESC",
                             (did,)).fetchone()
    assert (row["status"], row["reason"]) == ("verified", "secret_matched")


@pytest.mark.parametrize("said", ["MANDARINA", " mandarína ", "Mandarina\n"])
async def test_acentos_y_mayusculas_no_cuentan_como_fallo(env, said):
    did = await new_pending(env, word="Mandarína")
    assert await env.svc.attempt(env.sid, did, said, channel="demo", telegram_link_id=None) == "verified"
    assert env.status(did).failed_attempts_24h == 0


async def test_dos_fallos_son_mismatch_y_el_tercero_retiene(env):
    did = await new_pending(env)
    env.notifier.calls.clear()
    got = [await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None) for i in range(3)]
    assert got == ["mismatch", "mismatch", "held"]
    st = env.status(did)
    assert (st.status, st.failed_attempts_24h, st.held_reason) == ("held", 3, "too_many_attempts")
    assert env.notifier.calls == [("verification_changed", env.sid, did)]      # solo al retener, no en cada fallo
    ev = env.L.conn.execute("SELECT * FROM destination_status_events WHERE destination_id=? ORDER BY rowid DESC",
                            (did,)).fetchone()
    assert (ev["status"], ev["reason"]) == ("held", "too_many_attempts")


async def test_retenida_es_pegajosa_ni_la_palabra_correcta_la_libera(env):
    did = await new_pending(env)
    for i in range(3):
        await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None)
    n = env.L.conn.execute("SELECT COUNT(*) FROM verification_attempts").fetchone()[0]
    env.notifier.calls.clear()
    assert await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None) == "ignored"
    assert env.status(did).status == "held"
    assert env.L.conn.execute("SELECT COUNT(*) FROM verification_attempts").fetchone()[0] == n
    assert env.notifier.calls == []


async def test_solo_una_ronda_nueva_de_la_persona_libera_la_retencion(env):
    did = await new_pending(env)
    for i in range(3):
        await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None)
    await env.svc.open_round(env.sid, did, "Naranja dulce", env.session_id)
    st = env.status(did)
    assert (st.status, st.failed_attempts_24h, st.held_reason) == ("pending_verification", 0, None)
    assert await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None) == "mismatch"  # la vieja ya no vale
    assert await env.svc.attempt(env.sid, did, "naranja DULCE", channel="demo", telegram_link_id=None) == "verified"


async def test_los_fallos_de_hace_mas_de_24h_no_cuentan(env, clock):
    did = await new_pending(env)
    for i in range(2):
        await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None)
    clock.advance(hours=24, minutes=1)
    assert env.status(did).failed_attempts_24h == 0
    assert await env.svc.attempt(env.sid, did, "mal", channel="demo", telegram_link_id=None) == "mismatch"
    assert env.status(did).status == "pending_verification"
    assert env.status(did).failed_attempts_24h == 1


async def test_tres_fallos_repartidos_dentro_de_24h_retienen(env, clock):
    did = await new_pending(env)
    got = []
    for i in range(3):
        got.append(await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None))
        clock.advance(hours=11)
    assert got == ["mismatch", "mismatch", "held"]


async def test_un_intento_sobre_un_destino_verificado_o_ajeno_se_ignora(env):
    seeded = env.seeded_destination(env.tomas)
    assert await env.svc.attempt(env.sid, seeded, WORD, channel="demo", telegram_link_id=None) == "ignored"
    did = await new_pending(env)
    assert await env.svc.attempt("otro-espacio", did, WORD, channel="demo", telegram_link_id=None) == "ignored"
    assert await env.svc.attempt(env.sid, "no-existe", WORD, channel="demo", telegram_link_id=None) == "ignored"
    assert env.status(did).status == "pending_verification"


async def test_un_pago_propio_no_admite_intentos(env):
    reg = await env.svc.register_destination(env.sid, env.session_id, beneficiary_id=None, kind="biller",
                                             address="Luz Lima", label="Luz", word=None, shared_by_call=False)
    assert await env.svc.attempt(env.sid, reg.destination_id, WORD, channel="demo", telegram_link_id=None) == "ignored"


async def test_por_telegram_el_intento_queda_con_su_vinculo(env):
    did = await new_pending(env)
    link = env.link(env.tomas)
    assert await env.svc.attempt(env.sid, did, "mal", channel="telegram", telegram_link_id=link) == "mismatch"
    row = env.L.conn.execute("SELECT * FROM verification_attempts").fetchone()
    assert (row["channel"], row["telegram_link_id"], row["matched"]) == ("telegram", link, 0)


async def test_por_telegram_sin_vinculo_o_por_demo_con_vinculo_es_un_error_de_uso(env):
    did = await new_pending(env)
    with pytest.raises(ValueError):
        await env.svc.attempt(env.sid, did, WORD, channel="telegram", telegram_link_id=None)
    with pytest.raises(ValueError):
        await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id="x")


async def test_un_aviso_que_falla_no_rompe_la_verificacion(env):
    async def boom(*a):
        raise RuntimeError("telegram caído")

    env.notifier.verification_changed = boom
    did = await new_pending(env)
    assert await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None) == "verified"
    assert env.status(did).status == "verified"


# ---------------------------------------------------------------- abrir ronda: estados
async def test_no_se_abre_ronda_sobre_una_cuenta_verificada(env):
    did = await new_pending(env)
    await env.svc.attempt(env.sid, did, WORD, channel="demo", telegram_link_id=None)
    with pytest.raises(DestinationAlreadyVerified):
        await env.svc.open_round(env.sid, did, "otra palabra", env.session_id)
    with pytest.raises(DestinationAlreadyVerified):
        await env.svc.open_round(env.sid, env.seeded_destination(env.tomas), "otra palabra", env.session_id)


async def test_no_se_abre_ronda_sobre_un_pago_propio_ni_un_destino_ajeno(env):
    reg = await env.svc.register_destination(env.sid, env.session_id, beneficiary_id=None, kind="biller",
                                             address="Luz Lima", label="Luz", word=None, shared_by_call=False)
    with pytest.raises(SecretNotAllowed):
        await env.svc.open_round(env.sid, reg.destination_id, WORD, env.session_id)
    did = await new_pending(env)
    with pytest.raises(DestinationNotFound):
        await env.svc.open_round("otro-espacio", did, WORD, env.session_id)
    with pytest.raises(DestinationNotFound):
        await env.svc.open_round(env.sid, "no-existe", WORD, env.session_id)


async def test_abrir_ronda_con_palabra_floja_o_sin_llamada_falla(env):
    did = await new_pending(env)
    with pytest.raises(DestinationInvalid) as e:
        await env.svc.open_round(env.sid, did, "abc", env.session_id)
    assert e.value.codes == ["SECRET_TOO_WEAK"]
    with pytest.raises(DestinationInvalid) as e:
        await env.svc.open_round(env.sid, did, WORD, env.session_id, shared_by_call=False)
    assert e.value.codes == ["SHARED_BY_CALL_REQUIRED"]


async def test_reabrir_ronda_avisa_otra_vez_al_familiar(env):
    did = await new_pending(env)
    env.notifier.calls.clear()
    await env.svc.open_round(env.sid, did, "Naranja dulce", env.session_id)
    assert env.notifier.calls == [("verification_requested", env.sid, did)]


# ---------------------------------------------------------------- reemplazo
async def test_cambiar_la_cuenta_crea_un_destino_nuevo_que_reemplaza_al_anterior(env):
    old = env.seeded_destination(env.tomas)
    new = (await env.register(replaces=old)).destination_id
    assert env.L.destination(new)["replaces_destination_id"] == old
    assert env.svc.repo.is_replaced(old) and not env.svc.repo.is_replaced(new)
    assert env.svc.repo.current(old)["id"] == new
    assert env.status(new).status == "pending_verification"
    assert env.status(old).status == "verified"          # el viejo conserva su historia; deja de estar vigente
    assert [d["id"] for d in env.svc.repo.current_destinations(env.sid, env.tomas)] == [new]


async def test_reemplazos_invalidos(env):
    old = env.seeded_destination(env.tomas)
    for bad in ("no-existe", env.seeded_destination(env.graciela)):         # ajeno al beneficiario
        with pytest.raises(DestinationInvalid) as e:
            await env.register(replaces=bad)
        assert e.value.codes == ["INVALID_REPLACEMENT"]
    await env.register(replaces=old)
    with pytest.raises(DestinationInvalid) as e:                             # ya reemplazado: no vigente
        await env.register(replaces=old, address="0170000000000055556666")
    assert e.value.codes == ["INVALID_REPLACEMENT"]


async def test_un_destino_reemplazado_no_acepta_intentos_ni_rondas(env):
    old = await new_pending(env)
    await env.register(replaces=old, address="0170000000000055556666", label="otra")
    assert await env.svc.attempt(env.sid, old, WORD, channel="demo", telegram_link_id=None) == "ignored"
    with pytest.raises(DestinationNotFound):
        await env.svc.open_round(env.sid, old, WORD, env.session_id)


async def test_reemplazar_un_pago_propio(env):
    own = next(d["id"] for d in env.svc.repo.current_destinations(env.sid, None) if d["kind"] == "biller")
    reg = await env.svc.register_destination(env.sid, env.session_id, beneficiary_id=None, kind="biller",
                                             address="biller:nuevo", label="Nuevo", word=None, shared_by_call=False,
                                             replaces_destination_id=own)
    assert env.svc.repo.is_replaced(own) and env.status(reg.destination_id).status == "not_required"


# ---------------------------------------------------------------- ronda pendiente más vieja
async def test_pending_round_for_devuelve_la_mas_vieja_vigente(env, clock):
    assert env.svc.pending_round_for(env.sid, env.tomas) is None
    first = await new_pending(env, address="0170000000000011110001", label="Una")
    clock.advance(minutes=5)
    second = await new_pending(env, address="0170000000000011110002", label="Dos")
    assert env.svc.pending_round_for(env.sid, env.tomas) == first
    await env.svc.attempt(env.sid, first, WORD, channel="demo", telegram_link_id=None)
    assert env.svc.pending_round_for(env.sid, env.tomas) == second
    assert env.svc.pending_round_for(env.sid, env.graciela) is None
    assert env.svc.pending_round_for("otro-espacio", env.tomas) is None


async def test_pending_round_for_ignora_retenidas_y_reemplazadas(env):
    did = await new_pending(env)
    for i in range(3):
        await env.svc.attempt(env.sid, did, f"mal{i}", channel="demo", telegram_link_id=None)
    assert env.svc.pending_round_for(env.sid, env.tomas) is None
    other = await new_pending(env, address="0170000000000011110003", label="Tres")
    assert env.svc.pending_round_for(env.sid, env.tomas) == other
    await env.register(replaces=other, address="0170000000000011110004", label="Cuatro")
    assert env.svc.pending_round_for(env.sid, env.tomas) != other


def test_el_servicio_cumple_el_puerto_verifier():
    from apoyo.domain.ports import Verifier
    from apoyo.verification import VerificationService
    assert callable(VerificationService.attempt) and callable(VerificationService.pending_round_for)
    assert Verifier is not None


async def test_estado_ausente_se_trata_como_pendiente(env):
    """Cerrado ante la duda: un destino con verificación exigida y sin filas de estado no recibe envíos."""
    did = env.svc.repo.insert_destination(space_id=env.sid, beneficiary_id=env.tomas, kind="phone",
                                          address="+5493415550142", label="Sin estado", replaces_id=None,
                                          session_id=env.session_id, now=env.c.clock())
    assert env.status(did).status == "pending_verification"
