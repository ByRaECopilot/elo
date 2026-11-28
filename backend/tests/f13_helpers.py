"""Utilidades de F-13: servicio de verificación sobre un contenedor real, notificador espía y chat vinculado."""

from __future__ import annotations

from apoyo.domain import iso
from apoyo.ledger import new_id, sha256
from apoyo.verification import VerificationService

from .helpers import make, new_space

WORD = "Mandarina"


class SpyNotifier:
    """Notificador que registra qué se avisó (cumple el puerto `Notifier`)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def cut_recorded(self, space_id, cut_run_id):
        self.calls.append(("cut_recorded", space_id, cut_run_id))

    async def approval_closed(self, space_id, approval_id):
        self.calls.append(("approval_closed", space_id, approval_id))

    async def verification_changed(self, space_id, destination_id):
        self.calls.append(("verification_changed", space_id, destination_id))

    async def verification_requested(self, space_id, destination_id):
        self.calls.append(("verification_requested", space_id, destination_id))

    def kinds(self) -> list[str]:
        return [k for k, _, _ in self.calls]


class Env:
    """Un espacio con Lucía sembrada (Graciela y Tomás con cuenta `verified`) y un servicio con notificador espía."""

    def __init__(self, c, sid: str, notifier: SpyNotifier) -> None:
        self.c, self.L, self.sid, self.notifier = c, c.ledger, sid, notifier
        self.svc = VerificationService(c.ledger, notifier, c.clock)
        self.session_id = self.mk_session(sid)
        self.tomas = next(b["id"] for b in self.L.beneficiaries(sid) if b["display_name"] == "Tomás")
        self.graciela = next(b["id"] for b in self.L.beneficiaries(sid) if b["display_name"] == "Graciela")

    def mk_session(self, space_id: str) -> str:
        now = self.c.clock()
        sid = sha256(new_id())
        self.L.create_session(sid_hash=sid, space_id=space_id, csrf_hash="x", now=now, expires=now)
        return sid

    def seeded_destination(self, beneficiary_id: str) -> str:
        return self.L.conn.execute("SELECT id FROM destinations WHERE space_id=? AND beneficiary_id=?",
                                   (self.sid, beneficiary_id)).fetchone()["id"]

    async def register(self, *, beneficiary_id=None, kind="bank_account", address="0170000000000099887766",
                       label="Tomás · cuenta nueva", word=WORD, replaces=None, shared=True, space_id=None):
        return await self.svc.register_destination(
            space_id or self.sid, self.session_id, beneficiary_id=beneficiary_id or self.tomas, kind=kind,
            address=address, label=label, word=word, shared_by_call=shared, replaces_destination_id=replaces)

    def link(self, beneficiary_id: str, space_id: str | None = None) -> str:
        """Un chat de Telegram vinculado al familiar (la fila que F-12 escribe al abrir el link)."""
        sid = space_id or self.sid
        now = iso(self.c.clock())
        inv, link = new_id(), new_id()
        self.L.conn.execute(
            "INSERT INTO telegram_invites(id,space_id,role,beneficiary_id,token_hash,created_session_id,created_at,"
            "expires_at) VALUES(?,?,'beneficiary',?,?,?,?,?)",
            (inv, sid, beneficiary_id, new_id(), self.session_id, now, now))
        self.L.conn.execute(
            "INSERT INTO telegram_links(id,space_id,role,beneficiary_id,invite_id,telegram_user_id,chat_id,linked_at) "
            "VALUES(?,?,'beneficiary',?,?,111,111,?)", (link, sid, beneficiary_id, inv, now))
        return link

    def status(self, did: str):
        return self.svc.status(did, self.c.clock())

    def dump_db(self) -> str:
        """Todo el contenido del registro como texto: para comprobar que la palabra no está en ninguna tabla."""
        out = []
        for (name,) in self.L.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in self.L.conn.execute(f"SELECT * FROM {name}").fetchall():
                out.append(repr(tuple(row)))
        return "\n".join(out)


async def build_env(settings, clock, prices) -> Env:
    c = make(settings, clock, prices)
    sid = await new_space(c)
    return Env(c, sid, SpyNotifier())


class FakeInvites:
    """`InviteIssuer` de prueba: sin Telegram real. `disabled=True` imita TELEGRAM_MODE=off."""

    def __init__(self, *, disabled: bool = False, linked: set[str] | None = None) -> None:
        self.disabled, self.linked, self.issued = disabled, linked or set(), []

    def issue(self, space_id, *, role, beneficiary_id, session_id):
        from apoyo.domain.ports import TelegramDisabled
        if self.disabled:
            raise TelegramDisabled("telegram apagado")
        self.issued.append((space_id, role, beneficiary_id, session_id))
        return f"https://t.me/apoyo_bot?start=tok{len(self.issued)}", "2026-12-01T14:00:00.000Z"

    def is_linked(self, space_id, beneficiary_id):
        return beneficiary_id in self.linked

    def telegram_status(self, space_id):
        from apoyo.domain.ports import TelegramStatus
        return TelegramStatus("off", None, False)
