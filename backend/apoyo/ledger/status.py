"""Estado de una intención: UNA sola definición (database.md §6), usada por la API y por la política.

Se evalúa en orden; gana la primera condición que aplica. Va parametrizada por `now` (no es una VIEW)
para que los tests controlen el reloj: una aprobación vencida es `expired` aunque nadie haya barrido.
"""

from __future__ import annotations

from datetime import datetime

from apoyo.domain.timeutil import iso

_STATUS_SQL = """
WITH
lv AS (
  SELECT v.intent_id, v.outcome FROM policy_verdicts v
  WHERE v.rowid = (SELECT v2.rowid FROM policy_verdicts v2 WHERE v2.intent_id = v.intent_id
                   ORDER BY v2.evaluated_at DESC, v2.rowid DESC LIMIT 1)
),
lr AS (
  SELECT r.start_id, r.outcome FROM execution_results r
  WHERE r.rowid = (SELECT r2.rowid FROM execution_results r2 WHERE r2.start_id = r.start_id
                   ORDER BY r2.recorded_at DESC, r2.rowid DESC LIMIT 1)
)
SELECT i.id AS intent_id, i.space_id AS space_id,
  CASE
    WHEN lr.outcome = 'succeeded' THEN 'executed'
    WHEN lr.outcome = 'failed' THEN 'failed'
    WHEN st.id IS NOT NULL THEN 'unknown'
    WHEN lv.outcome = 'blocked' THEN 'blocked'
    WHEN d.decision = 'rejected' THEN 'rejected'
    WHEN d.decision = 'expired' OR (ar.id IS NOT NULL AND d.id IS NULL AND :now > ar.expires_at) THEN 'expired'
    WHEN lv.outcome = 'needs_approval' AND d.id IS NULL THEN 'pending_approval'
    ELSE 'queued'
  END AS status
FROM intents i
LEFT JOIN execution_starts st ON st.intent_id = i.id
LEFT JOIN lr ON lr.start_id = st.id
LEFT JOIN lv ON lv.intent_id = i.id
LEFT JOIN approval_requests ar ON ar.intent_id = i.id
LEFT JOIN approval_decisions d ON d.approval_request_id = ar.id
"""


def intent_status_query(now: datetime) -> tuple[str, dict]:
    """Devuelve (sql, params) con columnas intent_id, space_id, status."""
    return _STATUS_SQL, {"now": iso(now)}
