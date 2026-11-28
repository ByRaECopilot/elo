"""F-13 · la palabra: normalización, scrypt con sal por ronda y comparación en tiempo constante."""

from __future__ import annotations

import asyncio
import json

import pytest

from apoyo.verification.secret import (
    SecretHash,
    hash_secret,
    normalize_secret,
    secret_problems,
    verify_secret,
)


@pytest.mark.parametrize("raw,expected", [
    ("Mandarina", "mandarina"),
    ("  Álamo   Verde ", "alamo verde"),
    ("CAFÉ", "cafe"),
    ("ñandú", "nandu"),            # NFKD quita la marca diacrítica
    ("Straße", "strasse"),         # casefold, no solo lower
    ("a\t b\n c", "a b c"),
    ("ｆｕｌｌ", "full"),          # compatibilidad NFKD
])
def test_normalizacion(raw, expected):
    assert normalize_secret(raw) == expected


def test_el_hash_es_scrypt_con_los_parametros_del_contrato():
    h = hash_secret("Mandarina")
    assert h.kdf == "scrypt"
    assert json.loads(h.kdf_params) == {"n": 16384, "r": 8, "p": 1, "dklen": 32}
    assert len(bytes.fromhex(h.salt_hex)) == 16
    assert len(bytes.fromhex(h.hash_hex)) == 32
    assert "mandarina" not in json.dumps(h.__dict__).lower()


def test_cada_ronda_usa_una_sal_distinta():
    a, b = hash_secret("mandarina"), hash_secret("mandarina")
    assert a.salt_hex != b.salt_hex and a.hash_hex != b.hash_hex


@pytest.mark.parametrize("said", ["mandarina", "MANDARINA", "  Mandarína ", "mandarina\n"])
def test_acento_mayuscula_o_espacio_dicho_por_telefono_no_cuenta_como_fallo(said):
    assert verify_secret(said, hash_secret("Mandarina"))


@pytest.mark.parametrize("said", ["mandarinas", "naranja", "", "mandarin a"])
def test_otra_palabra_no_coincide(said):
    assert not verify_secret(said, hash_secret("Mandarina"))


def test_la_comparacion_usa_compare_digest(monkeypatch):
    import hmac
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    verify_secret("x" * 5, hash_secret("x" * 5))
    assert calls


def test_un_hash_ajeno_no_valida():
    stored = SecretHash("scrypt", hash_secret("x").kdf_params, "00" * 16, "11" * 32)
    assert not verify_secret("mandarina", stored)


def test_validez_de_la_palabra():
    assert secret_problems("Mandarina", "Tomás") == []
    assert secret_problems("abc", "Tomás") == ["SECRET_TOO_WEAK"]
    assert secret_problems("  a   b ", "Tomás") == ["SECRET_TOO_WEAK"]         # normalizada «a b»: 3
    assert secret_problems("ab xy", "Tomás") == []
    assert secret_problems("TOMÁS", "Tomás") == ["SECRET_TOO_WEAK"]              # igual al nombre normalizado
    assert secret_problems("xy" * 32, "Tomás") == []
    assert secret_problems("xy" * 32 + "z", "Tomás") == ["SECRET_TOO_WEAK"]


@pytest.mark.parametrize("word", ["1234", "0000", "abcd", "123456", "ab12", "a1b2", "aaaa", "AAAA aaaa", "hola", "Hola",
                                  "qwerty", "password", "Contraseña", "1 2 3 4 5", "abc 123"])
def test_las_palabras_triviales_no_valen(word):
    assert secret_problems(word, "Tomás") == ["SECRET_TOO_WEAK"]


@pytest.mark.parametrize("word", ["Mandarina", "naranja dulce", "cuyo", "ñandú 42", "Perro Azul 42"])
def test_las_palabras_normales_valen(word):
    assert secret_problems(word, "Tomás") == []


async def test_el_scrypt_corre_fuera_del_event_loop():
    """Mientras el hash corre en un hilo, el loop sigue atendiendo."""
    from apoyo.verification.secret import hash_secret_async
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0)
            ticks += 1

    t = asyncio.create_task(ticker())
    h = await hash_secret_async("mandarina")
    t.cancel()
    assert verify_secret("mandarina", h)
    assert ticks > 0
