"""Repositorio de destinos y de la palabra secreta (database.md §2). Las tablas son del esquema del registro:
aquí solo se leen y se insertan filas, siempre append-only.

Vigente(d) = d si ningún destino lo reemplaza; si no, el vigente de su reemplazo (functional.md §7.3).
Estado de verificación = `requires_verification = 0` → `not_required`; si no, el de la última fila de
`destination_status_events` (sin filas → `pending_verification`: cerrado ante la duda).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from apoyo.domain import iso, parse_iso
from apoyo.domain.verification import ATTEMPT_WINDOW, MAX_FAILED_ATTEMPTS, DestinationVerification

from . import Ledger, new_id

_NOT_REPLACED = "NOT EXISTS (SELECT 1 FROM destinations r WHERE r.replaces_destination_id = d.id)"


class DestinationRepo:
    def __init__(self, ledger: Ledger) -> None:
        self.L = ledger

    # ---------------------------------------------------------------- lectura
    def destination(self, did: str | None) -> sqlite3.Row | None:
        return self.L.destination(did)

    def is_replaced(self, did: str) -> bool:
        return self.L.replacement_of(did) is not None

    def current(self, did: str) -> sqlite3.Row | None:
        """El destino vigente de la cadena de reemplazos que empieza en `did`."""
        return self.L.current_destination(did)

    def current_destinations(self, space_id: str, beneficiary_id: str | None | bool = False) -> list[sqlite3.Row]:
        """Vigentes del espacio. `beneficiary_id`: un id, `None` (propios) o `False` (todos)."""
        sql = f"SELECT d.* FROM destinations d WHERE d.space_id=? AND {_NOT_REPLACED}"
        params: list = [space_id]
        if beneficiary_id is not False:
            if beneficiary_id is None:
                sql += " AND d.beneficiary_id IS NULL"
            else:
                sql += " AND d.beneficiary_id=?"
                params.append(beneficiary_id)
        return self.L._all(sql + " ORDER BY d.rowid", *params)

    def current_with_address(self, space_id: str, kind: str, address: str) -> sqlite3.Row | None:
        return self.L._one(
            f"SELECT d.* FROM destinations d WHERE d.space_id=? AND d.kind=? AND d.address_normalized=? "
            f"AND {_NOT_REPLACED} LIMIT 1", space_id, kind, address)

    def last_status_event(self, did: str) -> sqlite3.Row | None:
        return self.L._one("SELECT * FROM destination_status_events WHERE destination_id=? "
                           "ORDER BY created_at DESC, rowid DESC LIMIT 1", did)

    def latest_secret(self, did: str) -> sqlite3.Row | None:
        return self.L._one("SELECT * FROM destination_secrets WHERE destination_id=? "
                           "ORDER BY created_at DESC, rowid DESC LIMIT 1", did)

    def failed_attempts(self, secret_id: str, now: datetime) -> int:
        row = self.L._one("SELECT COUNT(*) AS n FROM verification_attempts WHERE secret_id=? AND matched=0 "
                          "AND attempted_at > ?", secret_id, iso(now - ATTEMPT_WINDOW))
        return int(row["n"])

    def status(self, did: str) -> str:
        """`not_required` | `pending_verification` | `verified` | `held` (una sola derivación para todos)."""
        if self.destination(did) is None:
            raise KeyError(did)
        return self.L.verification_state(did)

    def verification(self, did: str, now: datetime) -> DestinationVerification:
        d = self.destination(did)
        if d is None:
            raise KeyError(did)
        created = parse_iso(d["created_at"])
        status = self.status(did)
        if status == "not_required":
            return DestinationVerification("not_required", created)
        ev = self.last_status_event(did)
        since = parse_iso(ev["created_at"]) if ev else created
        secret = self.latest_secret(did)
        failed = self.failed_attempts(secret["id"], now) if secret else 0
        return DestinationVerification(status, since, failed, MAX_FAILED_ATTEMPTS,
                                       "too_many_attempts" if status == "held" else None)

    def oldest_pending_round(self, space_id: str, beneficiary_id: str) -> str | None:
        pending = []
        for d in self.current_destinations(space_id, beneficiary_id):
            ev = self.last_status_event(d["id"])
            if d["requires_verification"] and (ev is None or ev["status"] == "pending_verification"):
                pending.append((ev["created_at"] if ev else d["created_at"], d["id"]))
        return min(pending)[1] if pending else None

    # ---------------------------------------------------------------- escritura (dentro de `ledger.tx()`)
    def insert_destination(self, *, space_id: str, beneficiary_id: str | None, kind: str, address: str, label: str,
                           replaces_id: str | None, session_id: str, now: datetime) -> str:
        return self.L.add_destination(space_id=space_id, kind=kind, address=address, label=label,
                                      provenance="user_registered", beneficiary_id=beneficiary_id, now=now,
                                      created_session_id=session_id, replaces_destination_id=replaces_id)

    def insert_round(self, *, space_id: str, destination_id: str, kdf: str, kdf_params: str, salt_hex: str,
                     hash_hex: str, session_id: str, now: datetime) -> str:
        """Una ronda = la palabra hasheada + el estado `pending_verification` (`secret_set`), en el mismo paso."""
        sid = new_id()
        self.L.conn.execute(
            "INSERT INTO destination_secrets(id,space_id,destination_id,kdf,kdf_params,salt_hex,hash_hex,"
            "shared_by_call,set_session_id,created_at) VALUES(?,?,?,?,?,?,?,1,?,?)",
            (sid, space_id, destination_id, kdf, kdf_params, salt_hex, hash_hex, session_id, iso(now)))
        self.insert_status(space_id, destination_id, "pending_verification", "secret_set", sid, now)
        return sid

    def insert_status(self, space_id: str, destination_id: str, status: str, reason: str, secret_id: str | None,
                      now: datetime) -> None:
        self.L.add_destination_status(space_id=space_id, destination_id=destination_id, status=status, reason=reason,
                                      secret_id=secret_id, now=now)

    def insert_attempt(self, *, space_id: str, destination_id: str, secret_id: str, channel: str,
                       telegram_link_id: str | None, matched: bool, now: datetime) -> None:
        """El texto respondido no se guarda: solo si coincidió."""
        self.L.conn.execute(
            "INSERT INTO verification_attempts(id,space_id,destination_id,secret_id,channel,telegram_link_id,"
            "matched,attempted_at) VALUES(?,?,?,?,?,?,?,?)",
            (new_id(), space_id, destination_id, secret_id, channel, telegram_link_id, int(matched), iso(now)))
