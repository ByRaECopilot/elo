"""Gastos como los ve la API (api-contract §3.8): cada pago de belo con su categoría y el desglose por categoría."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from apoyo.domain import Money, parse_iso
from apoyo.domain.expenses import CATEGORIES, CATEGORY_LABELS, is_doubtful
from apoyo.domain.timeutil import local_stamp


def categories_json() -> list[dict]:
    return [{"key": c, "label": CATEGORY_LABELS[c]} for c in CATEGORIES]


def expense_json(row: sqlite3.Row, tz: str) -> dict:
    occurred: datetime = parse_iso(row["occurred_at"])
    fx = None if row["fx_rate"] is None else {"rate": row["fx_rate"], "source": row["fx_source"]}
    return {
        "id": row["movement_id"], "merchant": row["counterparty"] or row["description"] or "Un comercio",
        "amount": Money(row["amount_minor"], row["currency"]).to_dict(),
        "usd": Money(row["usd_minor"], "USD").to_dict(), "fx": fx,
        "occurred_at": row["occurred_at"], "occurred_local": local_stamp(occurred, tz),
        "category": row["category"], "category_label": CATEGORY_LABELS[row["category"]],
        "categorized_by": row["categorized_by"], "doubtful": is_doubtful(row["category"], row["categorized_by"]),
        "note": row["note"],
    }


def breakdown(rows: list[sqlite3.Row]) -> list[dict]:
    """Por categoría: total en USD y lo que se pagó en cada moneda, de mayor a menor."""
    acc: dict[str, dict] = {}
    for r in rows:
        c = acc.setdefault(r["category"], {"usd": 0, "count": 0, "orig": {}})
        c["usd"] += r["usd_minor"]
        c["count"] += 1
        c["orig"][r["currency"]] = c["orig"].get(r["currency"], 0) + r["amount_minor"]
    out = [{"category": k, "label": CATEGORY_LABELS[k], "count": v["count"],
            "amount": Money(v["usd"], "USD").to_dict(),
            "original": [Money(a, cur).to_dict() for cur, a in sorted(v["orig"].items())]}
           for k, v in acc.items()]
    return sorted(out, key=lambda d: (-d["amount"]["amount_minor"], d["category"]))


def total_usd(rows: list[sqlite3.Row]) -> int:
    return sum(r["usd_minor"] for r in rows)


__all__ = ["breakdown", "categories_json", "expense_json", "total_usd"]
