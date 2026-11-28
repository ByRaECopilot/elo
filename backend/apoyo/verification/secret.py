"""La palabra secreta: normalización, scrypt con sal por ronda y comparación en tiempo constante.

Ni la palabra ni la respuesta del familiar salen de este módulo: solo se guarda el hash. scrypt es CPU, así que
quien corre dentro del event loop usa las variantes `*_async` (un hilo).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import unicodedata
from dataclasses import dataclass

KDF = "scrypt"
KDF_PARAMS = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
SALT_BYTES = 16
MIN_LEN, MAX_LEN = 4, 64
_SPACES = re.compile(r"\s+")


def normalize_secret(word: str) -> str:
    """NFKD, sin marcas diacríticas, casefold, espacios internos colapsados y sin espacios de borde."""
    decomposed = unicodedata.normalize("NFKD", word)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _SPACES.sub(" ", stripped.casefold()).strip()


@dataclass(frozen=True)
class SecretHash:
    kdf: str
    kdf_params: str     # JSON, tal como se guarda en destination_secrets
    salt_hex: str
    hash_hex: str


def _derive(normalized: str, salt: bytes, params: dict) -> bytes:
    return hashlib.scrypt(normalized.encode("utf-8"), salt=salt, n=params["n"], r=params["r"], p=params["p"],
                          dklen=params["dklen"])


def hash_secret(word: str) -> SecretHash:
    salt = os.urandom(SALT_BYTES)
    digest = _derive(normalize_secret(word), salt, KDF_PARAMS)
    return SecretHash(KDF, json.dumps(KDF_PARAMS, sort_keys=True, separators=(",", ":")), salt.hex(), digest.hex())


def verify_secret(word: str, stored: SecretHash) -> bool:
    if stored.kdf != KDF:
        return False
    digest = _derive(normalize_secret(word), bytes.fromhex(stored.salt_hex), json.loads(stored.kdf_params))
    return hmac.compare_digest(digest, bytes.fromhex(stored.hash_hex))


async def hash_secret_async(word: str) -> SecretHash:
    return await asyncio.to_thread(hash_secret, word)


async def verify_secret_async(word: str, stored: SecretHash) -> bool:
    return await asyncio.to_thread(verify_secret, word, stored)


# Palabras que cualquiera prueba primero (normalizadas: sin tildes ni espacios). Con 3 intentos por ronda bastan para
# adivinar «1234» o «hola».
COMMON_WORDS = frozenset({
    "abcd", "abcde", "abcdef", "abcdefg", "abcdefgh", "qwer", "qwert", "qwerty", "qwertyuiop", "asdf", "asdfg",
    "asdfgh", "zxcv", "zxcvbn", "hola", "holaa", "hello", "test", "prueba", "clave", "pass", "password", "passw0rd",
    "contrasena", "secreto", "secret", "palabra", "palabrasecreta", "admin", "root", "user", "usuario", "login",
    "casa", "amor", "familia", "dinero", "belo", "elo", "lucia", "mama", "papa",
})


def _is_trivial(compact: str) -> bool:
    """Sin 4 letras de verdad (solo dígitos, «ab12»), un solo carácter repetido o una palabra de la lista corta."""
    letters = sum(ch.isalpha() for ch in compact)
    return letters < MIN_LEN or len(set(compact)) == 1 or compact in COMMON_WORDS


def secret_problems(word: str, beneficiary_name: str) -> list[str]:
    """Códigos `details.code` de api-contract §4.3: 4..64 caracteres normalizados, con al menos 4 letras, ni triviales
    (solo dígitos, repetidas, lista de palabras comunes) ni iguales al nombre."""
    norm = normalize_secret(word)
    if (not MIN_LEN <= len(norm) <= MAX_LEN or norm == normalize_secret(beneficiary_name)
            or _is_trivial(norm.replace(" ", ""))):
        return ["SECRET_TOO_WEAK"]
    return []
