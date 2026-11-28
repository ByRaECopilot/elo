"""«Tu equipo»: colaboradores a los que la persona les paga el trabajo de un proyecto.

Un colaborador es un destinatario (beneficiario) con rol «equipo»: se reconoce por lo que la persona escribió en «Quién
es para ti». Su pago es una intención de apoyo con propósito «proyecto»; todo lo demás (palabra secreta, tope por
movimiento, OK sobre el umbral) es lo mismo que el apoyo familiar.
"""

from __future__ import annotations

import unicodedata

TEAM_PURPOSE = "proyecto"
TEAM_ROLES = frozenset({"colaborador", "colaboradora", "colaborador/a", "equipo", "mi equipo", "tu equipo"})


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def is_team_role(relationship: str | None) -> bool:
    """¿Lo que escribió la persona en «Quién es para ti» es un colaborador? Ignora mayúsculas y tildes."""
    return bool(relationship) and _fold(relationship) in TEAM_ROLES
