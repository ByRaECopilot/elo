"""Dirección de vuelta de belo pegada a mano (modo loopback).

belo solo acepta como `redirect_uri` un loopback http o los hosts de su lista, así que Elo registra
`http://127.0.0.1:<puerto>/callback`. Al aprobar, el navegador de la persona intenta abrir esa dirección, no carga
(nadie escucha ahí) y la persona copia la dirección de la barra y la pega en Elo. Esa dirección trae el `code` y el
`state`: este módulo la valida con un parser de URL, nunca con una expresión regular suelta.

Aquí no hay red ni almacén: solo se decide si el texto es la vuelta de belo y de qué trae. Nada de lo que reciba ni de
lo que devuelva (la URL, el code) llega a un mensaje de error ni a un log.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

LOOPBACK_PORT = 8765
LOOPBACK_PATH = "/callback"
LOOPBACK_REDIRECT_URI = f"http://127.0.0.1:{LOOPBACK_PORT}{LOOPBACK_PATH}"
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})
MAX_URL = 4096
MAX_CODE = 2048
MAX_STATE = 256
MAX_FIELDS = 20

NOT_BELO_URL = "BELO_PASTE_NOT_BELO_URL"
NO_CODE = "BELO_PASTE_NO_CODE"
DENIED = "BELO_PASTE_DENIED"

MESSAGES = {
    NOT_BELO_URL: "Esa no es la dirección de vuelta de belo. Es la que aparece en la barra de direcciones de la pestaña "
                  "de belo después de aprobar, y empieza con http://127.0.0.1.",
    NO_CODE: "La dirección no trae el código de autorización. Aprueba de nuevo en belo y copia la dirección completa.",
    DENIED: "belo no autorizó la conexión. Si fue un error, vuelve a conectar y aprueba en belo.",
}


class PasteError(Exception):
    """Dirección pegada inválida. `code` es estable (lo usa la pantalla); el mensaje es seguro para mostrar."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code, self.message = code, MESSAGES[code]


@dataclass(frozen=True)
class PastedCallback:
    code: str
    state: str


def _strip_invisible(text: str) -> str:
    """Quita los caracteres de formato invisibles (ancho cero, marcas bidireccionales, BOM…) que un copiado puede arrastrar."""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _has_forbidden_chars(text: str) -> bool:
    return any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text)


def parse_pasted(text: object) -> PastedCallback:
    """Valida la dirección pegada y devuelve su `code` y `state`.

    Antes de leer nada se quitan los caracteres invisibles y los espacios de los bordes. Exige esquema http, host `127.0.0.1` o `localhost` sin credenciales, el puerto y la ruta exactos del registro, un
    único `code` y un único `state` (un parámetro repetido es ambiguo y se rechaza) y ningún carácter de control. El
    fragmento se ignora. Cualquier otra cosa en la query se descarta: nunca llega al canje.
    """
    if not isinstance(text, str):
        raise PasteError(NOT_BELO_URL)
    text = _strip_invisible(text).strip()
    if not text or len(text) > MAX_URL or _has_forbidden_chars(text):
        raise PasteError(NOT_BELO_URL)
    if text.lower().startswith(tuple(f"{h}:{LOOPBACK_PORT}/" for h in ALLOWED_HOSTS)):
        text = f"http://{text}"                     # Safari en iPhone copia la barra de direcciones sin el «http://»
    try:
        parts = urlsplit(text)
        port, host = parts.port, parts.hostname
        fields = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=MAX_FIELDS)
    except ValueError:
        raise PasteError(NOT_BELO_URL) from None
    if (parts.scheme != "http" or host not in ALLOWED_HOSTS or port != LOOPBACK_PORT or parts.path != LOOPBACK_PATH
            or parts.netloc.lower() != f"{host}:{LOOPBACK_PORT}"):             # sin credenciales ni ceros de relleno
        raise PasteError(NOT_BELO_URL)
    values: dict[str, str] = {}
    for key, value in fields:
        if key in ("code", "state", "error"):
            if key in values:
                raise PasteError(NOT_BELO_URL)
            values[key] = value
    if values.get("error"):
        raise PasteError(DENIED)
    code, state = values.get("code", ""), values.get("state", "")
    if not code or len(code) > MAX_CODE or len(state) > MAX_STATE:
        raise PasteError(NO_CODE)
    return PastedCallback(code=code, state=state)
