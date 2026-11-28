"""Cifrado del vínculo de escritura con `BELO_WRITE_TOKEN_KEY`, una llave distinta de la de lectura (`BELO_TOKEN_KEY`).

El token de escritura vive en otro archivo y solo lo abre este paquete: la API, el LLM y Telegram no alcanzan la llave.
"""

from __future__ import annotations

import json
import logging

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger("apoyo.belo_write")


class WriteCipherError(Exception):
    """No se pudo descifrar el vínculo (otra llave o dato dañado): hay que reconectar. Sin eco del contenido."""


class WriteTokenCipher:
    def __init__(self, key: str) -> None:
        self._f = Fernet(key.encode())

    @staticmethod
    def build(key: str) -> "WriteTokenCipher | None":
        """None si la llave falta o no es Fernet válida: la escritura queda apagada, nunca a medias."""
        if not key.strip():
            return None
        try:
            return WriteTokenCipher(key.strip())
        except (ValueError, TypeError):
            log.error("BELO_WRITE_TOKEN_KEY no es una llave Fernet válida: la escritura queda apagada")
            return None

    def encrypt(self, data: dict) -> str:
        return self._f.encrypt(json.dumps(data).encode()).decode()

    def decrypt(self, blob: str) -> dict:
        try:
            data = json.loads(self._f.decrypt(blob.encode()))
        except (InvalidToken, ValueError):
            raise WriteCipherError("no pude descifrar el vínculo de escritura") from None
        if not isinstance(data, dict):
            raise WriteCipherError("el vínculo de escritura tiene forma inesperada")
        return data
