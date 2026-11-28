"""Lo mínimo que puede salir hacia el modelo cuando un gasto viene de la cuenta REAL de belo.

El texto de un movimiento real (comercio y descripción) lo escribe belo o un tercero y puede traer nombres de personas,
números de cuenta o de celular, correos y enlaces. Para categorizar solo hace falta el nombre de un comercio. Por eso,
en una cuenta real:

- si el texto parece un comercio, al modelo solo le llega ese texto, recortado y sin cifras sueltas;
- si trae cualquier dato personal (cifras largas, correo, enlace, usuario `@`, o un nombre propio de persona), no se
  envía nada: ese gasto se categoriza solo por reglas y, si no coinciden, queda en «other» para que la persona lo corrija.

La heurística prefiere callar: dos palabras seguidas con mayúscula inicial y sin marca de empresa se tratan como
nombre de persona. La demo no pasa por aquí: su texto es de ejemplo.
"""

from __future__ import annotations

import re
import unicodedata

MAX_LEN = 80
_EMAIL_OR_LINK = re.compile(r"@|https?:|www\.|\.com\b|\.pe\b|\.ar\b", re.IGNORECASE)
_LONG_DIGITS = re.compile(r"\d{4,}")
_WORD = re.compile(r"^[A-ZÁÉÍÓÚÑÜ][A-Za-záéíóúñüÁÉÍÓÚÑÜ]+$")           # inicial en mayúscula, el resto como sea
# Palabras que delatan un negocio y no una persona: formas legales y rubros comunes del texto de una compra.
_BUSINESS = frozenset("""
sa sac srl sas eirl llc inc ltd corp cia spa ltda
supermercado supermercados tienda tiendas farmacia botica restaurante restaurant pizzeria polleria cafeteria cafe
grifo gasolinera market store shop mall plaza centro banco hotel hostal clinica laboratorio taller libreria
panaderia bodega minimarket hipermercado ferreteria agencia inversiones comercial servicios distribuidora
importaciones constructora transportes taxi cine teatro gimnasio
""".split())


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def _looks_like_person(words: list[str]) -> bool:
    """Dos o más palabras seguidas con mayúscula inicial (también en MAYÚSCULAS) y ninguna marca de negocio."""
    run = 0
    for w in words:
        bare = w.rstrip(".")
        if _WORD.match(bare) and _fold(bare) not in _BUSINESS:
            run += 1
            if run >= 2:
                return True
        else:
            run = 0
    return False


def llm_safe_text(text: str | None) -> str | None:
    """El texto que se puede enviar al modelo, o None si no se debe enviar nada (solo reglas)."""
    clean = " ".join((text or "").split())
    if not clean:
        return None
    if _EMAIL_OR_LINK.search(clean) or _LONG_DIGITS.search(clean) or sum(c.isdigit() for c in clean) >= 6:
        return None
    words = re.findall(r"[^\W\d_]+\.?|\S", clean)
    if _looks_like_person([w for w in words if w[0].isalpha()]):
        return None
    return clean[:MAX_LEN]
