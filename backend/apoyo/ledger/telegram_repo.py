"""Repositorio de las tablas de Telegram del registro (database.md §5). Solo lee y escribe filas: el esquema es
del registro. Todas las tablas son append-only; «vigente» se deriva, nunca se actualiza."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from apoyo.domain import iso

if TYPE_CHECKING:
    from . import Ledger

INVITE_TTL = timedelta(hours=72)

# Un vínculo «de baja»: el más nuevo del dueño con este chat (Telegram nunca emite el id 0) deja al espacio sin vínculo
# vigente sin borrar ni editar nada. Quien lee el vínculo de la dueña lo ve como «no hay».
UNLINKED_CHAT = 0

# Vigente: el más nuevo por (espacio, rol) o por (espacio, beneficiario). El desempate es el orden de inserción.
_CURRENT = (
    "NOT EXISTS (SELECT 1 FROM telegram_links n WHERE n.space_id=l.space_id AND n.role=l.role "
    "AND COALESCE(n.beneficiary_id,'')=COALESCE(l.beneficiary_id,'') "
    "AND (n.linked_at > l.linked_at OR (n.linked_at = l.linked_at AND n.rowid > l.rowid)))"
)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class TelegramRepo:
    def __init__(self, ledger: Ledger) -> None:
        self._l = ledger

    # ---------------------------------------------------------------- invitaciones
    def create_invite(self, *, space_id: str, role: Literal["owner", "beneficiary"], beneficiary_id: str | None,
                      session_id: str, now: datetime) -> tuple[str, str]:
        """Devuelve (token en claro, expires_at). Solo se guarda el hash del token."""
        token = secrets.token_urlsafe(24)
        expires = iso(now + INVITE_TTL)
        self._l.conn.execute(
            "INSERT INTO telegram_invites(id,space_id,role,beneficiary_id,token_hash,created_session_id,created_at,"
            "expires_at) VALUES(?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, space_id, role, beneficiary_id, _hash(token), session_id, iso(now), expires))
        return token, expires

    def invite_count(self, space_id: str) -> int:
        return self._l._one("SELECT COUNT(*) AS n FROM telegram_invites WHERE space_id=?", space_id)["n"]

    def invite_by_token(self, token: str) -> sqlite3.Row | None:
        return self._l._one("SELECT * FROM telegram_invites WHERE token_hash=?", _hash(token))

    def invite_consumed(self, invite_id: str) -> bool:
        return self._l._one("SELECT 1 FROM telegram_links WHERE invite_id=?", invite_id) is not None

    # ---------------------------------------------------------------- vínculos
    def add_link(self, *, invite: sqlite3.Row, telegram_user_id: int, chat_id: int, now: datetime) -> str | None:
        """Consume la invitación. `invite_id` UNIQUE hace de candado: una segunda apertura devuelve None."""
        link_id = uuid.uuid4().hex
        try:
            self._l.conn.execute(
                "INSERT INTO telegram_links(id,space_id,role,beneficiary_id,invite_id,telegram_user_id,chat_id,"
                "linked_at) VALUES(?,?,?,?,?,?,?,?)",
                (link_id, invite["space_id"], invite["role"], invite["beneficiary_id"], invite["id"],
                 telegram_user_id, chat_id, iso(now)))
        except sqlite3.IntegrityError:
            return None
        return link_id

    def link(self, link_id: str) -> sqlite3.Row | None:
        return self._l._one("SELECT * FROM telegram_links WHERE id=?", link_id)

    def owner_link(self, space_id: str) -> sqlite3.Row | None:
        return self._l._one(
            f"SELECT l.* FROM telegram_links l WHERE l.space_id=? AND l.role='owner' AND l.chat_id<>{UNLINKED_CHAT} "
            f"AND {_CURRENT}", space_id)

    def unlink_owner(self, *, space_id: str, session_id: str, now: datetime) -> bool:
        """Desvincula el chat de la dueña de ESE espacio. Append-only: agrega una invitación y un vínculo de baja que
        pasan a ser los vigentes; el historial (avisos, decisiones) queda intacto. False si no había vínculo."""
        with self._l.tx():
            if self.owner_link(space_id) is None:
                return False
            invite_id = uuid.uuid4().hex
            self._l.conn.execute(
                "INSERT INTO telegram_invites(id,space_id,role,beneficiary_id,token_hash,created_session_id,created_at,"
                "expires_at) VALUES(?,?,'owner',NULL,?,?,?,?)",
                (invite_id, space_id, _hash(secrets.token_urlsafe(24)), session_id, iso(now), iso(now)))
            self._l.conn.execute(
                "INSERT INTO telegram_links(id,space_id,role,beneficiary_id,invite_id,telegram_user_id,chat_id,"
                "linked_at) VALUES(?,?,'owner',NULL,?,0,?,?)",
                (uuid.uuid4().hex, space_id, invite_id, UNLINKED_CHAT, iso(now)))
        return True

    def beneficiary_link(self, space_id: str, beneficiary_id: str) -> sqlite3.Row | None:
        return self._l._one(
            "SELECT l.* FROM telegram_links l WHERE l.space_id=? AND l.role='beneficiary' AND l.beneficiary_id=? "
            f"AND {_CURRENT}", space_id, beneficiary_id)

    def beneficiary_links(self, space_id: str) -> list[sqlite3.Row]:
        return self._l._all(
            f"SELECT l.* FROM telegram_links l WHERE l.space_id=? AND l.role='beneficiary' AND {_CURRENT}", space_id)

    def links_for_chat(self, chat_id: int) -> list[sqlite3.Row]:
        """Vínculos vigentes de un chat, el más viejo primero."""
        return self._l._all(
            f"SELECT l.* FROM telegram_links l WHERE l.chat_id=? AND {_CURRENT} ORDER BY l.linked_at, l.rowid",
            chat_id)

    def is_current_owner_link(self, space_id: str, link_id: str) -> bool:
        row = self.owner_link(space_id)
        return row is not None and row["id"] == link_id

    # ---------------------------------------------------------------- updates
    def claim_update(self, update_id: int, now: datetime) -> bool:
        """True la primera vez que se ve un `update_id`; False si ya se había reclamado."""
        cur = self._l.conn.execute("INSERT OR IGNORE INTO telegram_updates(update_id,received_at) VALUES(?,?)",
                                   (update_id, iso(now)))
        return cur.rowcount == 1

    def max_update_id(self) -> int | None:
        row = self._l._one("SELECT MAX(update_id) AS m FROM telegram_updates")
        return int(row["m"]) if row and row["m"] is not None else None

    # ---------------------------------------------------------------- avisos
    def add_notification(self, *, space_id: str, link_id: str, kind: str, subject_id: str | None,
                         message_id: int | None, error_type: str | None, now: datetime) -> None:
        outcome = "sent" if message_id is not None else "failed"
        self._l.conn.execute(
            "INSERT INTO notifications(id,space_id,telegram_link_id,kind,subject_id,telegram_message_id,outcome,"
            "error_type,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, space_id, link_id, kind, subject_id, message_id, outcome, error_type, iso(now)))

    def sent_notification(self, kind: str, subject_id: str) -> sqlite3.Row | None:
        """El aviso enviado más nuevo de ese tipo para ese sujeto (con su mensaje y el chat del vínculo)."""
        return self._l._one(
            "SELECT n.*, l.chat_id AS chat_id FROM notifications n JOIN telegram_links l ON l.id=n.telegram_link_id "
            "WHERE n.kind=? AND n.subject_id=? AND n.outcome='sent' ORDER BY n.created_at DESC, n.rowid DESC LIMIT 1",
            kind, subject_id)

    def notification_for_message(self, chat_id: int, message_id: int, kinds: tuple[str, ...]) -> sqlite3.Row | None:
        """El aviso enviado a ese chat con ese `message_id` (el de Telegram), si es de alguno de esos tipos."""
        marks = ",".join("?" * len(kinds))
        return self._l._one(
            "SELECT n.* FROM notifications n JOIN telegram_links l ON l.id=n.telegram_link_id "
            f"WHERE l.chat_id=? AND n.telegram_message_id=? AND n.outcome='sent' AND n.kind IN ({marks}) "
            "ORDER BY n.created_at DESC, n.rowid DESC LIMIT 1", chat_id, message_id, *kinds)

    # ---------------------------------------------------------------- borradores
    def add_draft(self, *, space_id: str, link_id: str, draft: dict, now: datetime) -> str:
        did = uuid.uuid4().hex
        self._l.conn.execute(
            "INSERT INTO mandate_drafts(id,space_id,channel,telegram_link_id,draft_json,created_at) "
            "VALUES(?,?,'telegram',?,?,?)",
            (did, space_id, link_id, json.dumps(draft, sort_keys=True, ensure_ascii=False), iso(now)))
        return did

    def latest_draft(self, space_id: str) -> sqlite3.Row | None:
        return self._l._one(
            "SELECT * FROM mandate_drafts WHERE space_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", space_id)
