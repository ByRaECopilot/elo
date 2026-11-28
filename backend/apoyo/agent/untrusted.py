"""Texto ajeno que entra a un prompt: se limpia antes de envolverlo, porque el modelo lo lee como parte del mensaje.

El texto de la persona (o el nombre de un comercio) va entre etiquetas. Si pudiera traer `<` o `>`, cerraría la
etiqueta y lo que sigue pasaría por instrucción del sistema; por eso aquí no sobrevive ningún delimitador, ni en
su forma normal ni en una equivalente (anchos completos, caracteres invisibles que parten la etiqueta).
"""

from __future__ import annotations

import unicodedata

_OPEN, _CLOSE = "\u2039", "\u203a"          # ‹ ›: se leen igual para una persona y no cierran nada
MAX_TEXT = 4000


def clean_untrusted(text: str, limit: int = MAX_TEXT) -> str:
    """NFKC (los `＜` de ancho completo pasan a `<`), sin controles ni invisibles (Cf), sin `<` ni `>`."""
    folded = unicodedata.normalize("NFKC", text)
    kept = "".join(
        ch for ch in folded
        if ch in "\n\t " or (unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")))
    return kept.replace("<", _OPEN).replace(">", _CLOSE)[:limit]


def wrap_untrusted(tag: str, text: str, limit: int = MAX_TEXT) -> tuple[str, str]:
    """(texto limpio, bloque para el prompt). El texto limpio es contra el que se ancla lo que diga el modelo."""
    cleaned = clean_untrusted(text, limit)
    return cleaned, f"<{tag}>\n{cleaned}\n</{tag}>"
