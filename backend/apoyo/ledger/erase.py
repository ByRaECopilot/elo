"""Borrado del espacio de una cuenta en el registro principal (la única excepción al append-only; ver `domain.purge`).

Solo sale lo de ese espacio. `fx_quotes` (cotizaciones públicas) y `telegram_updates` (ids de Telegram sin contenido) no
pertenecen a ninguna persona y se quedan.
"""

from __future__ import annotations

from apoyo.domain.purge import Delete, purge_rows

_OF_INTENTS = "intent_id IN (SELECT id FROM intents WHERE space_id=?)"


def _deletes(space_id: str) -> list[Delete]:
    s = (space_id,)
    return [
        ("approval_decisions", "approval_request_id IN (SELECT ar.id FROM approval_requests ar "
                               "JOIN intents i ON i.id=ar.intent_id WHERE i.space_id=?)", s),
        ("approval_requests", _OF_INTENTS, s),
        ("execution_results", "start_id IN (SELECT st.id FROM execution_starts st "
                              "JOIN intents i ON i.id=st.intent_id WHERE i.space_id=?)", s),
        ("execution_starts", _OF_INTENTS, s),
        ("policy_verdicts", _OF_INTENTS, s),
        ("expense_labels", "space_id=?", s),
        ("cut_incomes", "space_id=?", s),
        ("intents", "space_id=?", s),
        ("plans", "space_id=?", s),
        ("cut_runs", "space_id=?", s),
        ("demo_cut_requests", "space_id=?", s),
        ("notifications", "space_id=?", s),
        ("mandate_drafts", "space_id=?", s),
        ("telegram_links", "space_id=?", s),
        ("telegram_invites", "space_id=?", s),
        ("verification_attempts", "space_id=?", s),
        ("destination_status_events", "space_id=?", s),
        ("destination_secrets", "space_id=?", s),
        ("destinations", "space_id=?", s),
        ("beneficiaries", "space_id=?", s),
        ("observed_movements", "space_id=?", s),
        ("mandate_versions", "space_id=?", s),
        ("pause_events", "space_id=?", s),
        ("sessions", "space_id=?", s),
        ("spaces", "id=?", s),
    ]


def erase_space(ledger, space_id: str) -> dict[str, int]:
    """Borra el espacio y todo lo que cuelga de él, en una sola transacción. Devuelve filas borradas por tabla."""
    with ledger.tx():
        return purge_rows(ledger.conn, _deletes(space_id), in_tx=True)
