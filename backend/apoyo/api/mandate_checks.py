"""Revisión de las reglas de un plan contra el registro del espacio.

La comparten la firma (`POST /mandate`) y el borrador del onboarding, para que lo que el asistente da por bueno sea
exactamente lo que la firma acepta. Solo lee: no firma ni escribe nada.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from apoyo.domain import MandateRules, is_team_role, parse_iso
from apoyo.ledger import Ledger

THRESHOLD_COOLDOWN = timedelta(hours=24)


def threshold_available_at(ledger: Ledger, space_id: str) -> datetime | None:
    """Desde cuándo se puede volver a cambiar el umbral de confirmación (`approval_threshold_minor`) del plan firmado,
    o None si no hay una firma de la persona que lo fijara.

    Se deriva del historial de versiones, sin estado aparte: la referencia es la hora de la firma que FIJÓ el valor
    vigente, es decir, la última versión cuyo umbral difiere del de la versión anterior; la primera versión de una
    cuenta sin plan sembrado también lo fija. El plan sembrado de la demo (`preset`) aporta el valor anterior pero
    nunca una hora, y una firma que repite el valor tampoco mueve la referencia. Todas las firmas pasan por
    `POST /mandate`, así que esta función es la única regla."""
    last_change: datetime | None = None
    previous: int | None = None
    for row in ledger.mandate_history(space_id):
        minor = json.loads(row["rules_json"]).get("approval_threshold_minor")
        if row["source"] != "preset" and (previous is None or minor != previous):
            last_change = parse_iso(row["signed_at"])
        previous = minor
    return None if last_change is None else last_change + THRESHOLD_COOLDOWN


def threshold_cooldown(ledger: Ledger, space_id: str, rules: MandateRules, now: datetime) -> datetime | None:
    """El instante desde el que `rules` se puede firmar, si cambia el umbral vigente antes de tiempo; si no, None.
    Firmar con el mismo umbral (cambiando otra cosa) nunca espera. El primer plan no tiene umbral anterior."""
    cur = ledger.latest_mandate(space_id)
    if cur is None or json.loads(cur["rules_json"]).get("approval_threshold_minor") == rules.approval_threshold_minor:
        return None
    available_at = threshold_available_at(ledger, space_id)
    return available_at if available_at is not None and now < available_at else None


def mandate_issues(ledger: Ledger, space_id: str, rules: MandateRules) -> list[dict]:
    """Problemas de referencia y duplicados de `rules` en este espacio, como `{"path", "code"}` y en orden estable.

    Un destino pendiente, retenido o reemplazado se acepta: el bloqueo es al enviar (política), no al firmar.
    `SUPPORT_BEFORE_OBLIGATIONS` depende de lo que la persona reconoció y lo decide la ruta de firma."""
    L = ledger
    details: list[dict] = []
    dest_ids = ({o.destination_id for o in rules.obligations} | {s.destination_id for s in rules.support}
                | {m.destination_id for m in rules.team})
    own_space: set[str] = set()
    for did in sorted(dest_ids):
        d = L.destination(did)
        if d is None or d["space_id"] != space_id:
            details.append({"path": f"destination_id:{did}", "code": "UNREGISTERED_DESTINATION"})
        else:
            own_space.add(did)
    for s in rules.support:
        b = L.beneficiary(s.beneficiary_id)
        if b is None or b["space_id"] != space_id:
            details.append({"path": f"beneficiary_id:{s.beneficiary_id}", "code": "UNKNOWN_BENEFICIARY"})
        elif is_team_role(b["relationship"]):      # un colaborador se paga desde «Tu equipo», no como apoyo familiar
            details.append({"path": f"beneficiary_id:{s.beneficiary_id}", "code": "SUPPORT_BENEFICIARY_IS_TEAM"})
        elif s.destination_id in own_space and L.destination(s.destination_id)["beneficiary_id"] != s.beneficiary_id:
            details.append({"path": f"destination_id:{s.destination_id}", "code": "DESTINATION_BENEFICIARY_MISMATCH"})
    for m in rules.team:
        b = L.beneficiary(m.beneficiary_id)
        if b is None or b["space_id"] != space_id:
            details.append({"path": f"beneficiary_id:{m.beneficiary_id}", "code": "UNKNOWN_BENEFICIARY"})
        elif not is_team_role(b["relationship"]):
            details.append({"path": f"beneficiary_id:{m.beneficiary_id}", "code": "TEAM_BENEFICIARY_NOT_COLLABORATOR"})
        elif m.destination_id in own_space and L.destination(m.destination_id)["beneficiary_id"] != m.beneficiary_id:
            details.append({"path": f"destination_id:{m.destination_id}", "code": "DESTINATION_BENEFICIARY_MISMATCH"})
    team_keys = [(m.beneficiary_id, m.project.casefold()) for m in rules.team]
    if len(team_keys) != len(set(team_keys)):
        details.append({"path": "team", "code": "DUPLICATE_KEY"})
    for o in rules.obligations:
        if o.destination_id in own_space and L.destination(o.destination_id)["kind"] != "biller":
            details.append({"path": f"destination_id:{o.destination_id}", "code": "OBLIGATION_DESTINATION_KIND"})
    keys = [o.key for o in rules.obligations]
    if len(keys) != len(set(keys)):
        details.append({"path": "obligations", "code": "DUPLICATE_KEY"})
    if rules.cut_schedule.has_duplicates():
        details.append({"path": "cut_schedule.rules", "code": "DUPLICATE_CUT_RULE"})
    return details
