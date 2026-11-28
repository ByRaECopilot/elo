"""Repositorio de los gastos (database.md): un gasto es un movimiento `out` que el observador clasificó `other` (lo
que la persona paga con belo). Su categoría y su detalle viven en `expense_labels`, append-only: la revisión 1 la
escribe el agente y cada cambio de la persona es una revisión nueva. «Vigente» = la revisión más alta."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from apoyo.domain import iso, month_bounds_utc

if TYPE_CHECKING:
    from . import Ledger

_IS_EXPENSE = "m.direction='out' AND m.classification='other'"
_CURRENT = "l.revision=(SELECT MAX(x.revision) FROM expense_labels x WHERE x.movement_id=l.movement_id)"
_SELECT = (
    "SELECT m.id AS movement_id, m.space_id AS space_id, m.amount_minor AS amount_minor, m.currency AS currency, "
    "m.counterparty AS counterparty, m.description AS description, m.occurred_at AS occurred_at, "
    "l.id AS label_id, l.revision AS revision, l.category AS category, l.categorized_by AS categorized_by, "
    "l.note AS note, l.usd_minor AS usd_minor, l.fx_rate AS fx_rate, l.fx_source AS fx_source "
    "FROM observed_movements m JOIN expense_labels l ON l.movement_id=m.id"
)


class ExpenseRepo:
    def __init__(self, ledger: Ledger) -> None:
        self._l = ledger

    def unlabeled(self, space_id: str, limit: int = 50) -> list[sqlite3.Row]:
        """Gastos observados que el agente todavía no categorizó, los más viejos primero."""
        return self._l._all(
            "SELECT m.* FROM observed_movements m WHERE m.space_id=? AND " + _IS_EXPENSE +
            " AND NOT EXISTS (SELECT 1 FROM expense_labels l WHERE l.movement_id=m.id) "
            "ORDER BY m.occurred_at, m.rowid LIMIT ?", space_id, limit)

    def add_first_label(self, *, space_id: str, movement_id: str, category: str, categorized_by: str,
                        usd_minor: int, fx_rate: str | None, fx_source: str | None, now: datetime) -> bool:
        """Revisión 1. False si otro proceso ya categorizó ese gasto (la restricción única hace de candado)."""
        try:
            self._l.conn.execute(
                "INSERT INTO expense_labels(id,space_id,movement_id,revision,category,categorized_by,note,usd_minor,"
                "fx_rate,fx_source,channel,session_id,telegram_link_id,created_at) "
                "VALUES(?,?,?,1,?,?,NULL,?,?,?,'system',NULL,NULL,?)",
                (uuid.uuid4().hex, space_id, movement_id, category, categorized_by, usd_minor, fx_rate, fx_source,
                 iso(now)))
        except sqlite3.IntegrityError:
            return False
        return True

    def add_revision(self, *, previous: sqlite3.Row, category: str, categorized_by: str, note: str | None,
                     channel: str, session_id: str | None, telegram_link_id: str | None, now: datetime) -> bool:
        """Revisión siguiente sobre la vigente `previous` (misma conversión a USD). False si alguien se adelantó."""
        try:
            self._l.conn.execute(
                "INSERT INTO expense_labels(id,space_id,movement_id,revision,category,categorized_by,note,usd_minor,"
                "fx_rate,fx_source,channel,session_id,telegram_link_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, previous["space_id"], previous["movement_id"], previous["revision"] + 1, category,
                 categorized_by, note, previous["usd_minor"], previous["fx_rate"], previous["fx_source"], channel,
                 session_id, telegram_link_id, iso(now)))
        except sqlite3.IntegrityError:
            return False
        return True

    def get(self, movement_id: str) -> sqlite3.Row | None:
        """El gasto con su etiqueta vigente; None si no existe o aún no está categorizado."""
        return self._l._one(f"{_SELECT} WHERE m.id=? AND {_IS_EXPENSE} AND {_CURRENT}", movement_id)

    def month(self, space_id: str, month: str, tz: str) -> list[sqlite3.Row]:
        """Gastos del mes de negocio (por `occurred_at`), el más reciente primero."""
        lo, hi = month_bounds_utc(month, tz)
        return self._l._all(
            f"{_SELECT} WHERE m.space_id=? AND {_IS_EXPENSE} AND m.occurred_at>=? AND m.occurred_at<? AND {_CURRENT} "
            "ORDER BY m.occurred_at DESC, m.rowid DESC", space_id, lo, hi)

    def recent(self, space_id: str, limit: int = 30) -> list[sqlite3.Row]:
        return self._l._all(
            f"{_SELECT} WHERE m.space_id=? AND {_IS_EXPENSE} AND {_CURRENT} "
            "ORDER BY m.occurred_at DESC, m.rowid DESC LIMIT ?", space_id, limit)

    def count_with_prefix(self, space_id: str, external_prefix: str) -> int:
        row = self._l._one("SELECT COUNT(*) AS n FROM observed_movements WHERE space_id=? AND external_id LIKE ?",
                           space_id, external_prefix + "%")
        return int(row["n"])
