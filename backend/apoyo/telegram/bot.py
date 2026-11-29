"""El bot: un solo punto de entrada (`handle_update`) para webhook y polling.

Lo que el bot puede hacer está cerrado: vincular un chat, proponer borradores, corregir la categoría de un pago de belo (un registro: por
`ExpenseDesk`), informar, decidir aprobaciones (por `ApprovalDecider`) y recibir respuestas de verificación (por
`Verifier`). No crea ni cambia cuentas, no firma,
no corta y no mueve dinero. La palabra secreta jamás llega al modelo ni a un log.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from apoyo.config import Settings
from apoyo.domain import parse_iso
from apoyo.domain.expenses import CATEGORIES, ExpenseClaim
from apoyo.domain.orders import looks_like_order
from apoyo.domain.ports import ApprovalDecider, ExpenseDesk, OrderDesk, OrderOutcome, TelegramActor, Verifier
from apoyo.domain.types import ApoyoError, TransferAcceptanceRequired
from apoyo.ledger import Ledger

from . import texts
from .outbox import Outbox
from .transport import TelegramTransport
from .views import SpaceViews

log = logging.getLogger("apoyo.telegram")

_START = re.compile(r"^/start(?:@\w+)?(?:\s+(\S+))?\s*$")
_CALLBACK = re.compile(r"^ap:([0-9a-f]{32}):([ar])$")
_EXPENSE_CALLBACK = re.compile(r"^ec:([0-9a-f]{32}):(menu|" + "|".join(CATEGORIES) + ")$")
DraftFn = Callable[[str, str | None], Awaitable[Any]]
ClassifyFn = Callable[[str, str | None], Awaitable[Any]]    # -> objeto con `intent` y `expense`


class TelegramBot:
    def __init__(self, *, ledger: Ledger, transport: TelegramTransport, decider: ApprovalDecider, verifier: Verifier,
                 draft_mandate: DraftFn, views: SpaceViews, clock: Callable[[], datetime], settings: Settings,
                 outbox: Outbox | None = None, classify: ClassifyFn | None = None,
                 expenses: ExpenseDesk | None = None, orders: OrderDesk | None = None) -> None:
        self._ledger = ledger
        self._repo = ledger.telegram
        self._transport = transport
        self._decider = decider
        self._verifier = verifier
        self._draft = draft_mandate
        self._classify = classify
        self._expenses = expenses
        self._orders = orders
        self._views = views
        self._clock = clock
        self._settings = settings
        self._out = outbox or Outbox(ledger, transport, clock)
        self._draft_hits: dict[int, deque[datetime]] = defaultdict(deque)

    # ------------------------------------------------------------------ entrada
    async def handle_update(self, update: dict) -> None:
        """Nunca lanza: el fallo queda en el log con su tipo (jamás el contenido del mensaje)."""
        try:
            await self._handle(update)
        except Exception as exc:
            log.warning("telegram_update_failed type=%s", type(exc).__name__)

    async def _handle(self, update: dict) -> None:
        update_id = update.get("update_id")
        if not isinstance(update_id, int) or isinstance(update_id, bool):
            return
        if not self._repo.claim_update(update_id, self._clock()):
            return  # reintento del webhook o solape de polling: cada update se procesa una vez
        if isinstance(update.get("callback_query"), dict):
            await self._on_callback(update["callback_query"])
        elif isinstance(update.get("message"), dict):
            await self._on_message(update["message"])

    # ------------------------------------------------------------------ mensajes de texto
    async def _on_message(self, msg: dict) -> None:
        chat, sender, text = msg.get("chat") or {}, msg.get("from") or {}, msg.get("text")
        chat_id, user_id = chat.get("id"), sender.get("id")
        if chat.get("type") != "private" or sender.get("is_bot") or not isinstance(text, str):
            return
        if not isinstance(chat_id, int) or not isinstance(user_id, int):
            return
        message_id = msg.get("message_id") if isinstance(msg.get("message_id"), int) else None
        start = _START.match(text)

        # 1 · /start <token>
        if start and start.group(1):
            await self._start(chat_id, user_id, start.group(1))
            return

        links = self._repo.links_for_chat(chat_id)
        owner = next((link for link in reversed(links) if link["role"] == "owner"), None)  # el más nuevo
        rounds = self._pending_rounds(links)

        if start:  # /start sin token: nada que vincular
            if rounds:
                await self._ask_word(chat_id, *rounds[0])
            else:
                await self._send_plain(chat_id, texts.HELP if owner else
                                       texts.BENEFICIARY_ONLY if links else texts.START_NEEDS_INVITE)
            return

        # 2 · comandos de la dueña
        if text.startswith("/") and owner is not None:
            await self._command(chat_id, owner, text)
            return

        # 3 · ronda pendiente de un familiar, en cualquier espacio: ANTES de cualquier modelo
        if rounds:
            if texts.could_be_secret_word(text):
                await self._attempt(chat_id, message_id, text, *rounds[0])
            else:  # lo largo no es palabra: no cuenta como intento y, con una ronda pendiente, tampoco llega al modelo
                await self._send_plain(chat_id, texts.ONLY_THE_WORD)
            return

        # 4 · texto libre de la dueña
        if owner is not None:
            reply = msg.get("reply_to_message")
            reply_id = reply.get("message_id") if isinstance(reply, dict) else None
            await self._owner_text(chat_id, owner, text, reply_id if isinstance(reply_id, int) else None)
        elif links:  # 5
            await self._send_plain(chat_id, texts.BENEFICIARY_ONLY)
        else:  # 6
            await self._send_plain(chat_id, texts.START_NEEDS_INVITE)

    async def _send_plain(self, chat_id: int, text: str) -> None:
        try:
            await self._transport.send_message(chat_id, text)
        except Exception as exc:
            log.warning("telegram_reply_failed type=%s", type(exc).__name__)

    # ------------------------------------------------------------------ vínculo
    async def _start(self, chat_id: int, user_id: int, token: str) -> None:
        repo, now = self._repo, self._clock()
        invite = repo.invite_by_token(token)
        if invite is None or repo.invite_consumed(invite["id"]) or now > parse_iso(invite["expires_at"]):
            await self._send_plain(chat_id, texts.LINK_USED)
            return
        space_id = invite["space_id"]
        # Nadie es su propio familiar: sin esto la dueña confirmaría la palabra de una cuenta que ella cargó.
        if invite["role"] == "beneficiary":
            owner = repo.owner_link(space_id)
            if owner is not None and owner["telegram_user_id"] == user_id:
                await self._send_plain(chat_id, texts.CROSS_FOR_RELATIVE)
                return
        elif any(link["telegram_user_id"] == user_id for link in repo.beneficiary_links(space_id)):
            await self._send_plain(chat_id, texts.CROSS_ALREADY_RELATIVE)
            return
        with self._ledger.tx():
            link_id = repo.add_link(invite=invite, telegram_user_id=user_id, chat_id=chat_id, now=now)
        if link_id is None:
            await self._send_plain(chat_id, texts.LINK_USED)
            return
        link = repo.link(link_id)
        if invite["role"] == "owner":
            await self._out.send(space_id, link, "link_confirmed", link_id, texts.OWNER_LINKED)
            return
        dest_id = self._verifier.pending_round_for(space_id, invite["beneficiary_id"])
        if dest_id is not None:
            await self._ask_word(chat_id, link, dest_id)
        else:
            owner_name = self._views.owner_name(space_id)
            await self._out.send(space_id, link, "link_confirmed", link_id,
                                 f"Listo, quedó vinculado este chat. Cuando {owner_name} registre una cuenta para "
                                 "enviarte apoyo, te voy a pedir la palabra secreta que acordaron por llamada.")

    # ------------------------------------------------------------------ comandos y borradores (dueña)
    async def _command(self, chat_id: int, owner: sqlite3.Row, text: str) -> None:
        space_id = owner["space_id"]
        cmd = text.split()[0].split("@")[0].lower()
        if cmd == "/plan":
            lines = self._views.plan_lines(space_id)
            reply = "\n".join(lines) if lines else texts.NO_PLAN
        elif cmd == "/corte":
            reply = await self._views.period_text(space_id) or texts.NOT_AVAILABLE
        elif cmd == "/mes":
            reply = await self._views.month_text(space_id) or texts.NOT_AVAILABLE
        else:
            reply = texts.HELP
        await self._send_plain(chat_id, reply)

    def _draft_allowed(self, chat_id: int) -> bool:
        now, hits = self._clock(), self._draft_hits[chat_id]
        while hits and (now - hits[0]).total_seconds() >= 3600:
            hits.popleft()
        if len(hits) >= self._settings.telegram_text_rate_per_hour:
            return False
        hits.append(now)
        return True

    async def _owner_text(self, chat_id: int, owner: sqlite3.Row, text: str, reply_to: int | None = None) -> None:
        """El texto libre de la dueña es el único que llega al modelo. Una respuesta a un aviso de pago es el detalle
        de ese pago (no va al modelo). Si no, primero se decide qué es: un gasto contado se asocia a un pago que ya
        está en su cuenta de belo (nunca crea uno) y un cambio de plan sale como borrador sin ids que se firma en el
        panel; aquí no se aplica nada."""
        space_id = owner["space_id"]
        if reply_to is not None and await self._accept_transfer(chat_id, owner, text, reply_to):
            return
        if texts.looks_like_acceptance(text):
            await self._send_plain(chat_id, texts.ACCEPTANCE_NOT_REPLY)
            return
        if reply_to is not None and self._expenses is not None and await self._expense_detail(
                chat_id, owner, text, reply_to):
            return
        if not self._draft_allowed(chat_id):
            await self._send_plain(chat_id, texts.DRAFT_RATE)
            return
        if self._orders is not None and looks_like_order(text):
            outcome = await self._orders.handle(space_id, text)
            if outcome.kind != "not_order":
                await self._reply_order(chat_id, owner, outcome)
                return
        if self._classify is not None and self._expenses is not None:
            got = await self._classify(text, space_id)
            if got.intent == "expense" and got.expense is not None:
                await self._associate_expense(chat_id, owner, got.expense)
                return
            if got.intent == "other":
                await self._send_plain(chat_id, texts.NOT_UNDERSTOOD)
                return
        draft = await self._draft(text, space_id)
        if draft is None or not draft.rules:
            await self._send_plain(chat_id, texts.DRAFT_FAILED)
            return
        draft_id = self._repo.add_draft(
            space_id=space_id, link_id=owner["id"], now=self._clock(),
            draft={"rules": draft.rules, "missing": list(draft.missing), "warnings": list(draft.warnings)})
        await self._out.send(space_id, owner, "draft_ready", draft_id,
                             f"{texts.draft_summary(draft.rules)}\n\n{texts.DRAFT_READY}")

    async def _accept_transfer(self, chat_id: int, owner: sqlite3.Row, text: str, reply_to: int) -> bool:
        """True si `text` respondía al aviso de una aprobación que exige aceptación escrita y quedó resuelto: si coincide con la
        frase de la orden aprueba como el botón; si no, no se mueve nada y lo dice. Responder a una aprobación que no exige
        frase no aprueba nada: sigue su camino de siempre."""
        notice = self._repo.notification_for_message(chat_id, reply_to, ("approval_request",))
        space_id = owner["space_id"]
        if notice is None or notice["space_id"] != space_id or not notice["subject_id"]:
            return False
        approval_id = notice["subject_id"]
        phrase = self._decider.acceptance_required(space_id, approval_id)
        if not phrase:
            return False
        try:
            await self._decider.decide(space_id, TelegramActor(owner["id"]), approval_id, "approve", text)
        except TransferAcceptanceRequired as exc:
            await self._send_plain(chat_id, texts.ACCEPTANCE_MISMATCH.format(phrase=exc.phrase or phrase))
            return True
        except ApoyoError as exc:
            await self._send_plain(chat_id, exc.message or texts.NOT_ALLOWED)
            await self._refresh(space_id, approval_id)
            return True
        await self._send_plain(chat_id, "Listo.")
        await self._refresh(space_id, approval_id)
        return True

    async def _reply_order(self, chat_id: int, owner: sqlite3.Row, outcome: OrderOutcome) -> None:
        """Una orden armada sale con Aprobar / No enviar (el mismo OK que cualquier envío); lo demás, como texto."""
        space_id = owner["space_id"]
        if outcome.kind == "approval" and outcome.approval_id is not None:
            ap = outcome.approval_id
            await self._out.send(space_id, owner, "approval_request", ap, outcome.text,
                                 [(texts.APPROVE_LABEL, f"ap:{ap}:a"), (texts.REJECT_LABEL, f"ap:{ap}:r")])
            return
        text = outcome.text
        if outcome.kind == "new_account" and self._settings.public_origins:
            text = f"{text}\n{self._settings.public_origins[0].rstrip('/')}/#/plan/cuentame"
        await self._send_plain(chat_id, text)

    # ------------------------------------------------------------------ gastos (lo pagado con belo)
    async def _expense_detail(self, chat_id: int, owner: sqlite3.Row, text: str, reply_to: int) -> bool:
        """True si `text` respondía a un aviso de pago y quedó resuelto (detalle guardado o aclaración)."""
        notice = self._repo.notification_for_message(chat_id, reply_to, ("expense_notice", "expense_question"))
        if notice is None or notice["space_id"] != owner["space_id"]:
            return False
        if notice["subject_id"] is None:
            await self._send_plain(chat_id, texts.NOTE_NEEDS_SINGLE)
            return True
        try:
            row = self._expenses.relabel(owner["space_id"], notice["subject_id"], note=text, channel="telegram",
                                         telegram_link_id=owner["id"])
        except ApoyoError as exc:
            await self._send_plain(chat_id, exc.message or texts.NOT_ALLOWED)
            return True
        await self._send_plain(chat_id, texts.expense_detail_saved(row) if row["note"] else texts.NOT_UNDERSTOOD)
        return True

    async def _associate_expense(self, chat_id: int, owner: sqlite3.Row, claim: ExpenseClaim) -> None:
        """Lo que la dueña cuenta como gasto se busca entre sus pagos de belo; si no está, no se registra nada."""
        row = self._expenses.find_match(owner["space_id"], claim.amount_minor, claim.currency)
        if row is None:
            await self._send_plain(chat_id, texts.ONLY_BELO_EXPENSES)
            return
        if claim.note:
            try:
                row = self._expenses.relabel(owner["space_id"], row["movement_id"], note=claim.note,
                                             channel="telegram", telegram_link_id=owner["id"])
            except ApoyoError as exc:
                await self._send_plain(chat_id, exc.message or texts.NOT_ALLOWED)
                return
            await self._send_plain(chat_id, texts.expense_detail_saved(row))
        else:
            await self._send_plain(chat_id, texts.expense_found(row))

    async def _on_expense_callback(self, cb: dict, movement_id: str, action: str) -> None:
        """Botones de un aviso de pago: «Cambiar categoría» abre la lista y cada categoría la fija."""
        cb_id, sender, msg = cb["id"], cb.get("from") or {}, cb.get("message") or {}
        chat_id, user_id = (msg.get("chat") or {}).get("id"), sender.get("id")
        row = self._ledger.expenses.get(movement_id)
        owner = self._repo.owner_link(row["space_id"]) if row is not None else None
        # Solo la dueña vigente del espacio del gasto, desde su propio chat.
        if (owner is None or self._expenses is None or (msg.get("chat") or {}).get("type") != "private"
                or not isinstance(chat_id, int) or owner["telegram_user_id"] != user_id
                or owner["chat_id"] != chat_id):
            await self._answer(cb_id, texts.NOT_ALLOWED)
            return
        message_id = msg.get("message_id")
        if action == "menu":
            await self._answer(cb_id, "")
            await self._edit(chat_id, message_id, texts.expense_question(row), texts.category_buttons(movement_id))
            return
        try:
            row = self._expenses.relabel(row["space_id"], movement_id, category=action, channel="telegram",
                                         telegram_link_id=owner["id"])
        except ApoyoError as exc:
            await self._answer(cb_id, exc.message or texts.NOT_ALLOWED)
            return
        await self._answer(cb_id, "Listo.")
        await self._edit(chat_id, message_id, texts.expense_changed(row), None)

    async def _edit(self, chat_id: int, message_id: object, text: str,
                    buttons: list[tuple[str, str]] | None) -> None:
        if not isinstance(message_id, int):
            return
        try:
            await self._transport.edit_message(chat_id, message_id, text, buttons)
        except Exception as exc:
            log.warning("telegram_edit_failed type=%s", type(exc).__name__)

    # ------------------------------------------------------------------ palabra secreta (familiar)
    def _pending_rounds(self, links: list[sqlite3.Row]) -> list[tuple[sqlite3.Row, str]]:
        """(vínculo, destino) de cada familiar del chat con una ronda abierta; el vínculo más viejo primero."""
        out = []
        for link in links:
            if link["role"] != "beneficiary":
                continue
            dest_id = self._verifier.pending_round_for(link["space_id"], link["beneficiary_id"])
            if dest_id is not None:
                out.append((link, dest_id))
        return out

    async def _ask_word(self, chat_id: int, link: sqlite3.Row, dest_id: str) -> None:
        prompt = self._views.verification_prompt(link["space_id"], dest_id)
        if prompt is None:
            return
        await self._out.send(link["space_id"], link, "verification_prompt", dest_id,
                             texts.verification_request(prompt.owner_name, prompt.beneficiary_name, prompt.label,
                                                        prompt.masked_address, prompt.team))

    async def _attempt(self, chat_id: int, message_id: int | None, word: str, link: sqlite3.Row,
                       dest_id: str) -> None:
        """`word` solo viaja al verificador. No se registra, no se guarda y no llega al modelo."""
        space_id = link["space_id"]
        try:
            result = await self._verifier.attempt(space_id, dest_id, word, channel="telegram",
                                                  telegram_link_id=link["id"])
        except Exception as exc:
            log.warning("telegram_verify_failed type=%s", type(exc).__name__)
            await self._send_plain(chat_id, texts.VERIFY_UNAVAILABLE)
            return
        if message_id is not None:
            try:
                await self._transport.delete_message(chat_id, message_id)  # que la palabra no quede en el chat
            except Exception as exc:
                log.info("telegram_delete_failed type=%s", type(exc).__name__)
        prompt = self._views.verification_prompt(space_id, dest_id)
        label = prompt.label if prompt else "de tu apoyo"
        if result == "verified":
            reply = texts.verified_for_relative(label)
        elif result == "held":
            reply = texts.held_for_relative(prompt.owner_name if prompt else "Quien te apoya")
        elif result == "mismatch":
            reply = texts.mismatch(prompt.attempts_left if prompt else 0)
        else:
            reply = texts.ROUND_CLOSED
        await self._out.send(space_id, link, "verification_result", dest_id, reply)

    # ------------------------------------------------------------------ botones Aprobar / No enviar
    async def _on_callback(self, cb: dict) -> None:
        cb_id, sender, msg = cb.get("id"), cb.get("from") or {}, cb.get("message") or {}
        if not isinstance(cb_id, str):
            return
        chat_id, user_id = (msg.get("chat") or {}).get("id"), sender.get("id")
        undo = _EXPENSE_CALLBACK.match(cb.get("data") or "")
        if undo is not None:
            await self._on_expense_callback(cb, undo.group(1), undo.group(2))
            return
        match = _CALLBACK.match(cb.get("data") or "")
        if (match is None or (msg.get("chat") or {}).get("type") != "private"
                or not isinstance(chat_id, int) or not isinstance(user_id, int)):
            await self._answer(cb_id, texts.NOT_ALLOWED)
            return
        approval_id, action = match.group(1), match.group(2)
        space_id = self._space_of_approval(approval_id)
        owner = self._repo.owner_link(space_id) if space_id else None
        # La decisión se autentica por el vínculo del chat: tiene que ser la dueña vigente de ESE espacio.
        if owner is None or owner["telegram_user_id"] != user_id or owner["chat_id"] != chat_id:
            await self._answer(cb_id, texts.NOT_ALLOWED)
            return
        try:
            await self._decider.decide(space_id, TelegramActor(owner["id"]), approval_id,
                                       "approve" if action == "a" else "reject")
        except TransferAcceptanceRequired as exc:
            await self._answer(cb_id, "Falta tu aceptación escrita.")
            await self._send_plain(chat_id, texts.ACCEPTANCE_NEEDED.format(phrase=exc.phrase))
            return
        except ApoyoError as exc:
            await self._answer(cb_id, exc.message or texts.NOT_ALLOWED)
            await self._refresh(space_id, approval_id)
            return
        await self._answer(cb_id, "Listo.")
        await self._refresh(space_id, approval_id)

    def _space_of_approval(self, approval_id: str) -> str | None:
        req = self._ledger.approval_request(approval_id)
        intent = self._ledger.intent(req["intent_id"]) if req else None
        return intent["space_id"] if intent else None

    async def _answer(self, callback_id: str, text: str) -> None:
        try:
            await self._transport.answer_callback(callback_id, text)
        except Exception as exc:
            log.warning("telegram_answer_failed type=%s", type(exc).__name__)

    async def _refresh(self, space_id: str, approval_id: str) -> None:
        """Deja en el mensaje de la aprobación el estado real (no hace nada si ya lo dejó quien decidió)."""
        try:
            await self._out.close_approval(space_id, await self._views.approval_notice(space_id, approval_id))
        except Exception as exc:
            log.warning("telegram_refresh_failed type=%s", type(exc).__name__)
