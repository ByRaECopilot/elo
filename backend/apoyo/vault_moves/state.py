"""Estado de un movimiento: UNA sola definición, derivada del registro con `now` como parámetro.

Nada de columnas `status` que se actualicen. Dos reglas gobiernan todo:
  - Solo belo cierra: `succeeded` y `failed` salen de un evento cuyo `provider_status` es `success` o `failed`
    (o de una resolución del operador). Cualquier otra cosa que no se reconozca queda como `unknown`.
  - Desde el start, un movimiento cuenta como gastado y bloquea al siguiente salvo que esté `failed`.
Excepción deliberada y única: un movimiento que NUNCA salió hacia belo (`detail.sent == false`: el interruptor o una
guarda lo frenó antes de enviar) se cierra como `failed`, porque Elo sabe con certeza que no hubo llamada.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from apoyo.domain import iso, parse_iso
from apoyo.vault_contract import MAX_CODE_ATTEMPTS, MoveStatus, SecondFactor

SUBMIT_GRACE = timedelta(seconds=120)      # un start sin respuesta registrada pasado este plazo es `unknown`
CLOSED = frozenset({"succeeded", "reconciled", "mismatch", "failed"})


@dataclass(frozen=True)
class Derived:
    status: MoveStatus
    started: bool
    second_factor: SecondFactor | None = None
    operation_ref: str | None = None
    code_window_ends_at: datetime | None = None
    code_attempts_used: int = 0
    reason_code: str | None = None

    @property
    def counts_as_spent(self) -> bool:
        """Lo iniciado que belo no dio por fallido ya salió de la cuenta, a efectos de topes."""
        return self.started and self.status != "failed"

    @property
    def in_flight(self) -> bool:
        return self.started and self.status not in CLOSED


def _detail(row: sqlite3.Row) -> dict:
    try:
        data = json.loads(row["detail_json"])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def derive(move: sqlite3.Row, decision: sqlite3.Row | None, start: sqlite3.Row | None, events: list[sqlite3.Row],
           blocked_at_start: sqlite3.Row | None, now: datetime) -> Derived:
    """`blocked_at_start`: el veredicto `pre_initiate` si bloqueó (sin start)."""
    if decision is None:
        return Derived("expired" if iso(now) > move["expires_at"] else "proposed", False)
    if decision["decision"] == "rejected":
        return Derived("rejected", False)
    if decision["decision"] == "expired":
        return Derived("expired", False)
    if start is None:
        if blocked_at_start is not None and blocked_at_start["outcome"] == "blocked":
            return Derived("blocked", False, reason_code=blocked_at_start["primary_code"])
        return Derived("approved", False)

    attempts = sum(1 for e in events if e["kind"] == "code_submitted")
    init = next((e for e in events if e["kind"] == "initiate_result"), None)
    ref = next((e["provider_ref"] for e in events if e["provider_ref"]), None)
    second = _detail(init).get("second_factor") if init is not None else None
    window = _detail(init).get("code_window_ends_at") if init is not None else None
    window_end = parse_iso(window) if isinstance(window, str) else None
    common = dict(started=True, second_factor=second, operation_ref=ref, code_window_ends_at=window_end,
                  code_attempts_used=attempts)

    # El último evento que trae estado manda. `code_submitted` trae `unknown`: un código enviado sin respuesta
    # registrada es ambiguo hasta que haya un `confirm_result`.
    with_status = [e for e in events if e["provider_status"] is not None]
    closing = next((e for e in reversed(with_status) if e["provider_status"] in ("success", "failed")), None)
    if closing is not None:
        if closing["provider_status"] == "failed":
            return Derived("failed", reason_code=closing["error_code"], **common)
        recon = next((e for e in reversed(events) if e["kind"] == "reconciliation"), None)
        if recon is None:
            return Derived("succeeded", **common)
        ok = _detail(recon).get("ok")
        return Derived("succeeded" if ok is None else "reconciled" if ok is True else "mismatch", **common)

    if init is None:
        age = now - parse_iso(start["started_at"])
        return Derived("submitting" if age < SUBMIT_GRACE else "unknown", reason_code=None, **common)

    last = with_status[-1] if with_status else init
    status = last["provider_status"]
    if status == "awaiting_code":
        by_belo = second == "approve_in_belo"
        open_window = window_end is not None and now <= window_end
        if open_window and (by_belo or attempts < MAX_CODE_ATTEMPTS):
            return Derived("awaiting_code", **common)
        return Derived("unknown", reason_code="CODE_WINDOW_CLOSED" if not open_window else "CODE_ATTEMPTS_EXHAUSTED",
                       **common)
    if status == "pending":
        # Variante A: un `pending` sin que belo haya aceptado un código no es «procesando», es «sigue esperando el
        # código» y la ventana ya se cerró: queda ambiguo, nunca `settling` ni `failed`.
        code_accepted = any(e["kind"] == "confirm_result" and e["provider_status"] == "pending" for e in events)
        if second == "code_in_elo" and not code_accepted and window_end is not None and now > window_end:
            return Derived("unknown", reason_code="CODE_WINDOW_CLOSED", **common)
        return Derived("settling", **common)
    return Derived("unknown", reason_code=last["error_code"], **common)


def derive_from_store(store, move: sqlite3.Row, now: datetime) -> Derived:
    """Atajo: lee del repositorio lo que `derive` necesita. Es la única forma de derivar fuera de las pruebas unitarias."""
    return derive(move, store.decision(move["id"]), store.start(move["id"]), store.events(move["id"]),
                  store.latest_verdict(move["id"], "pre_initiate"), now)
