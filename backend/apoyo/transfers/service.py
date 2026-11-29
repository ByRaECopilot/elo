"""Transferencias y cambios de moneda reales por belo para las órdenes de la persona. Implementa el puerto `TransferDesk`.

Hay dos tipos de orden con el MISMO camino y el mismo registro de eventos: la transferencia belo→belo en USDT y el cambio
USDT↔soles (PERt). Todo lo que sigue vale para los dos; donde cambia, se dice. Los topes son distintos: el cambio tiene el
suyo, fijo en código (`SWAP_CAP_MINOR`); la transferencia solo tiene tope si la configuración lo fija (`transfer_cap_minor`).

El camino completo, y quién decide cada paso:

1. La persona da la orden en Elo. El guardián la evalúa y exige su OK (palabra secreta del destino, plan, kill switch).
2. `prepare` pide a belo la COTIZACIÓN (`belo_preview_transfer`): monto, comisión, cambio, débitos y vencimiento. Antes de eso
   el código aplica sus reglas duras: solo belo→belo en USDT, a un destino ya registrado y verificado, y dentro del tope
   por operación y por día que corresponda a la orden. Nada de esto sale del modelo.
3. La persona ve la cotización y da su OK final en Elo (la aprobación del guardián).
4. `execute` confirma en belo UNA sola vez (`belo_confirm_transfer`). belo no ejecuta al confirmar: le pide al titular que
   apruebe en su app. Elo NO maneja códigos: el titular aprueba allí y belo se los manda por su canal.
5. `poll_open` lee `belo_get_transaction` hasta que belo diga `success` o `failed` (con `approval` `rejected`/`expired`, no
   ejecutó nada) y anota el cierre.

Reglas que este módulo hace cumplir: una confirmación NUNCA se reintenta ni se repite (el inicio se escribe ANTES de llamar
a belo y una orden con inicio no vuelve a confirmar); una cotización vencida no se confirma (se pide otra con una orden
nueva); lo desconocido cuenta como gastado; todo queda en el registro de eventos (append-only) y en el registro principal
(`execution_starts`/`execution_results`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path

from apoyo.belo import OperationReceipt
from apoyo.belo_write.port import WriteNotSent
from apoyo.belo_write.transfer import ConfirmAck, SwapQuote, TransferPort, TransferQuote, TransferUnavailable
from apoyo.config import OPEN_TOKEN
from apoyo.domain.timeutil import iso, local_hhmm, parse_iso
from apoyo.domain.ports import TransferPrepared, TransferRefused
from apoyo.ledger import Ledger

from .store import TransferOrder, TransferStore

log = logging.getLogger("apoyo.transfers")

SWAP_CAP_MINOR = 100                       # tope del CAMBIO de moneda: 1 USDT por operación y por día (24 h móviles), fijo en código
REQUIRED_SCOPE = "transfers:initiate"
SWAP_REQUIRED_SCOPE = "swaps:execute"
SWAP_MAX_DEVIATION = Decimal("0.02")       # el precio de belo puede salirse 2 % de la banda bid/ask pública; más, no se ofrece
SWAP_BAND_PAIRS = ("USDT/PERt", "USDT/PEN")   # cómo puede llamar belo al par en su lista pública de precios
Band = Callable[[tuple[str, ...], datetime], Awaitable[tuple[Decimal, Decimal] | None]]
MIN_QUOTE_LIFE = timedelta(seconds=45)     # una cotización que vence antes de que alguien la pueda aprobar no se ofrece
CONFIRM_MARGIN = timedelta(seconds=5)
LOCK_WAIT_S = 3.0                          # esperar el candado + abrir (5 s) + llamar (6 s) cabe en el tope del ejecutor (15 s)
_TAG = re.compile(r"^[a-z0-9][a-z0-9._-]{1,38}$")      # un belotag; una dirección on-chain no pasa (largo y mayúsculas)
_NO_RAIL_BANK = ("belo no tiene un riel hacia cuentas bancarias de Perú: solo envía entre cuentas de belo. "
                 "Queda como propuesta y la haces tú.")
DAILY_CAP_TEXT = "El tope es de {cap} al día (24 horas). No moví nada."
_TRANSFER_CAP_TEXT = "Elo envía como máximo {cap} por operación. No moví nada."
_SWAP_CAP_TEXT = "Elo cambia como máximo {cap} por operación. No moví nada."
_SWAP_OFF = "Todavía no cambio monedas por ti: hazlo en la app de belo."
_NO_RAIL_OTHER = ("Por ahora solo envío dólares (USDT) a un usuario de belo ya registrado y confirmado. "
                  "Queda como propuesta y la haces tú.")


class TransferService:
    def __init__(self, *, store: TransferStore, client: TransferPort, link, ledger: Ledger,
                 clock: Callable[[], datetime], kill_switch_file: str, transfer_space_id: str = "",
                 swap_space_id: str = "", transfer_cap_minor: int | None = None, band: Band | None = None,
                 read_linked: Callable[[str], bool] | None = None,
                 write_permitted: Callable[[str], bool] | None = None) -> None:
        """`transfer_space_id` / `swap_space_id`: qué espacios pueden dar cada tipo de orden; vacío = apagado, `*` = cualquier
        espacio con permiso de escritura guardado, otro valor = solo ese espacio.
        `read_linked`: ¿el vínculo de LECTURA del espacio sigue vigente? Sin él, la escritura no opera: la persona que
        desconectó su belo no deja un permiso para mover dinero por detrás.
        `write_permitted`: ¿la cuenta del espacio sigue en `BELO_WRITE_ALLOWED_EMAILS`? Quitar a alguien (o vaciar la lista)
        apaga sus órdenes aunque conserve un permiso guardado.
        `transfer_cap_minor`: tope (centavos de USDT) por operación y por 24 h de las TRANSFERENCIAS; None = sin tope. El
        cambio de moneda no lo usa: tiene `SWAP_CAP_MINOR`."""
        self._store, self._client, self._link, self._ledger = store, client, link, ledger
        self._clock, self._kill_file, self._band = clock, kill_switch_file, band
        self._transfer_space, self._swap_space = transfer_space_id, swap_space_id
        self._transfer_cap = transfer_cap_minor
        self._read_linked, self._write_permitted = read_linked, write_permitted
        self._locks: dict[str, asyncio.Lock] = {}      # un candado por espacio: un confirm lento no frena a los demás
        self._in_flight: set[str] = set()      # órdenes cuyo confirm está en el aire: el sondeo no las toca

    @property
    def store(self) -> TransferStore:
        return self._store

    # ------------------------------------------------------------------ capacidad
    @staticmethod
    def _enabled_for(setting: str, space_id: str) -> bool:
        """`setting` vacío = apagado; `*` = cualquier espacio (aún le falta su propio permiso guardado); otro = solo ese."""
        return bool(setting) and bool(space_id) and (setting == OPEN_TOKEN or setting == space_id)

    def _granted(self, space_id: str, needed: str) -> bool:
        if self._read_linked is not None and not self._read_linked(space_id):
            return False                          # sin lectura vinculada, no se prepara, no se confirma y no se declara nada
        if self._write_permitted is not None and not self._write_permitted(space_id):
            return False                          # la cuenta ya no está habilitada para operar
        scope = self._link.scope(space_id)
        return (self._link.present(space_id) and not self._link.expired(space_id)
                and needed in (scope or "").split())

    def can_transfer(self, space_id: str) -> bool:
        """`transfer` se declara solo con la bandera prendida, el espacio habilitado y un vínculo de escritura vigente cuyo
        permiso concedido incluye `transfers:initiate`."""
        return self._enabled_for(self._transfer_space, space_id) and self._granted(space_id, REQUIRED_SCOPE)

    def can_swap(self, space_id: str) -> bool:
        """`swap` se declara solo con su propia bandera, su espacio habilitado y un vínculo vigente que incluya `swaps:execute`."""
        return self._enabled_for(self._swap_space, space_id) and self._granted(space_id, SWAP_REQUIRED_SCOPE)

    def _can(self, order: TransferOrder) -> bool:
        return self.can_swap(order.space_id) if order.kind == "swap" else self.can_transfer(order.space_id)

    def routes(self, space_id: str) -> bool:
        return self.can_transfer(space_id)

    def _space_lock(self, space_id: str) -> asyncio.Lock:
        return self._locks.setdefault(space_id, asyncio.Lock())

    def _kill(self) -> bool:
        return Path(self._kill_file).exists()

    def acceptance_phrase(self, intent_id: str) -> str:
        """La frase que la persona escribe para dar su OK a una TRANSFERENCIA a otra cuenta (monto y moneda de la orden). Vacía
        si la intención no es una transferencia por belo (un cambio de moneda no la pide)."""
        order = self._store.order_for_intent(intent_id)
        if order is None or order.kind == "swap":
            return ""
        return f"Acepto transferir {Decimal(order.amount_minor) / 100:.2f} USDT a otras cuentas"

    # ------------------------------------------------------------------ 2. cotizar
    async def prepare(self, space_id: str, *, kind: str, address: str, amount_minor: int,
                      currency: str) -> TransferPrepared | TransferRefused:
        if not self.can_transfer(space_id):
            return TransferRefused("propose", "TRANSFER_OFF", _NO_RAIL_OTHER)
        if currency != "USD":
            return TransferRefused("propose", "NO_RAIL", _NO_RAIL_OTHER)
        if kind != "belo_tag" or not _TAG.match(address or ""):
            return TransferRefused("propose", "NO_RAIL", _NO_RAIL_BANK)
        cap_minor = self._transfer_cap
        if cap_minor is not None and amount_minor > cap_minor:
            return TransferRefused("refuse", "OVER_CAP", _TRANSFER_CAP_TEXT.format(cap=_usdt(cap_minor)))
        if self._kill():
            return TransferRefused("refuse", "KILL_SWITCH", "El agente está detenido por el operador. No moví nada.")
        now = self._clock()
        if cap_minor is not None and self._store.spent_minor(space_id, now, kind="transfer") + amount_minor > cap_minor:
            return TransferRefused("refuse", "DAILY_CAP", DAILY_CAP_TEXT.format(cap=_usdt(cap_minor)))
        try:
            quote = await self._client.preview(space_id=space_id, address=address, address_type="BELOTAG",
                                               amount=Decimal(amount_minor) / 100)
        except (WriteNotSent, TransferUnavailable) as exc:
            log.info("transfer_preview_unavailable code=%s", getattr(exc, "code", None) or str(exc))
            return self._unavailable()
        except Exception as exc:  # noqa: BLE001 — una cotización no mueve dinero: cualquier fallo es «no se pudo»
            log.warning("transfer_preview_error type=%s", type(exc).__name__)
            return self._unavailable()
        problem = self._quote_problem(quote, amount_minor, now)
        if problem is not None:
            log.warning("transfer_quote_rejected code=%s", problem)
            return self._unavailable()
        ref = _new_ref()
        self._store.append(ref, space_id, "previewed", {
            "amount_minor": amount_minor, "address": address, "address_type": "BELOTAG",
            "transaction_id": quote.transaction_id, "expires_at": iso(quote.expires_at),
            "quote": {"amount": str(quote.amount), "fee": str(quote.fee), "exchange_rate": quote.exchange_rate,
                      "debits": list(quote.debits)}}, now)
        return TransferPrepared(ref, self._quote_line(self._store.order(ref), space_id))

    @staticmethod
    def _unavailable() -> TransferRefused:
        return TransferRefused("unavailable", "QUOTE_UNAVAILABLE",
                               "No pude pedirle a belo la cotización ahora. No moví nada; inténtalo en un momento.")

    @staticmethod
    def _quote_problem(q: TransferQuote, amount_minor: int, now: datetime) -> str | None:
        """La cotización debe ser EXACTAMENTE lo pedido: el monto, sin comisión (belo→belo es gratis) y con tiempo."""
        if q.amount != Decimal(amount_minor) / 100:
            return "AMOUNT_MISMATCH"
        if q.fee != 0:
            return "FEE_NOT_ZERO"
        if not _debits_match(q):
            return "DEBITS_MISMATCH"
        if q.expires_at - now < MIN_QUOTE_LIFE:
            return "QUOTE_TOO_SHORT"
        return None

    # ------------------------------------------------------------------ 2b. cotizar un cambio de moneda
    async def prepare_swap(self, space_id: str, *, amount: Decimal, currency: str) -> TransferPrepared | TransferRefused:
        """USDT → soles (`currency="USDT"`, el monto es en USDT) o soles → USDT (`currency="PERt"`, el monto es en soles). Un solo
        par, USDT/PERt. La cotización de belo se compara con el bid/ask PÚBLICO de belo: si el precio se sale de la banda más
        de `SWAP_MAX_DEVIATION`, o no hay banda con qué comparar, no se ofrece."""
        if not self.can_swap(space_id):
            return TransferRefused("propose", "SWAP_OFF", _SWAP_OFF)
        if currency not in ("USDT", "PERt") or not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0 \
                or amount != amount.quantize(Decimal("0.01")):
            return TransferRefused("refuse", "SWAP_AMOUNT", "No entendí el monto del cambio. No moví nada.")
        cap = _usdt(SWAP_CAP_MINOR)
        if self._kill():
            return TransferRefused("refuse", "KILL_SWITCH", "El agente está detenido por el operador. No moví nada.")
        now = self._clock()
        spent = self._store.spent_minor(space_id, now, kind="swap")
        if currency == "USDT" and int(amount * 100) > SWAP_CAP_MINOR:
            return TransferRefused("refuse", "OVER_CAP", _SWAP_CAP_TEXT.format(cap=cap))
        if spent >= SWAP_CAP_MINOR or (currency == "USDT" and spent + int(amount * 100) > SWAP_CAP_MINOR):
            return TransferRefused("refuse", "DAILY_CAP", DAILY_CAP_TEXT.format(cap=cap))
        band = await self._band(SWAP_BAND_PAIRS, now) if self._band is not None else None
        if band is None:
            log.info("swap_band_unavailable")
            return TransferRefused("unavailable", "NO_PUBLIC_PRICE",
                                   "No pude comparar con el precio público de belo ahora. No moví nada; inténtalo en un momento.")
        side, quote_currency = ("SELL", "USDT") if currency == "USDT" else ("BUY", "PERt")
        try:
            quote = await self._client.preview_swap(space_id=space_id, side=side, quote_currency=quote_currency,
                                                    amount=amount)
        except (WriteNotSent, TransferUnavailable) as exc:
            log.info("swap_preview_unavailable code=%s", getattr(exc, "code", None) or str(exc))
            return self._unavailable()
        except Exception as exc:  # noqa: BLE001 — una cotización no mueve dinero: cualquier fallo es «no se pudo»
            log.warning("swap_preview_error type=%s", type(exc).__name__)
            return self._unavailable()
        problem = self._swap_problem(quote, currency, amount, band, now)
        if problem is not None:
            log.warning("swap_quote_rejected code=%s", problem)
            return self._unavailable()
        usdt_minor = int((quote.usdt * 100).to_integral_value(rounding=ROUND_CEILING))      # nunca se cuenta de menos
        if usdt_minor > SWAP_CAP_MINOR:
            return TransferRefused("refuse", "OVER_CAP", _SWAP_CAP_TEXT.format(cap=cap))
        if spent + usdt_minor > SWAP_CAP_MINOR:
            return TransferRefused("refuse", "DAILY_CAP", DAILY_CAP_TEXT.format(cap=cap))
        ref = _new_ref()
        self._store.append(ref, space_id, "previewed", {
            "kind": "swap", "amount_minor": usdt_minor, "address": "", "address_type": "SWAP",
            "transaction_id": quote.transaction_id, "expires_at": iso(quote.expires_at),
            "quote": {"direction": "USDT_TO_PEN" if currency == "USDT" else "PEN_TO_USDT", "price": str(quote.price),
                      "usdt": str(quote.usdt), "pen": str(quote.pen), "band": [str(band[0]), str(band[1])]}}, now)
        return TransferPrepared(ref, self._quote_line(self._store.order(ref), space_id), usdt_minor)

    @staticmethod
    def _swap_problem(q: SwapQuote, currency: str, amount: Decimal, band: tuple[Decimal, Decimal], now: datetime) -> str | None:
        """La pata que la persona pidió debe ser EXACTAMENTE su monto, el precio debe caer en la banda pública (con holgura) y
        la cotización debe tener tiempo."""
        if (q.usdt if currency == "USDT" else q.pen) != amount:
            return "AMOUNT_MISMATCH"
        lo, hi = band[0] * (1 - SWAP_MAX_DEVIATION), band[1] * (1 + SWAP_MAX_DEVIATION)
        if not lo <= q.price <= hi:
            return "PRICE_DEVIATION"
        if q.expires_at - now < MIN_QUOTE_LIFE:
            return "QUOTE_TOO_SHORT"
        return None

    # ------------------------------------------------------------------ ligar a la intención y textos
    def link(self, order_ref: str, intent_id: str, idempotency_key: str) -> None:
        order = self._store.order(order_ref)
        if order is not None:
            self._store.append(order_ref, order.space_id, "linked",
                               {"intent_id": intent_id, "idempotency_key": idempotency_key}, self._clock())

    def _quote_line(self, order: TransferOrder | None, space_id: str) -> str:
        if order is None or order.expires_at is None:
            return ""
        q = order.quote
        tz = self._ledger.space(space_id)["timezone"]
        if order.kind == "swap":
            give, get = _legs_text(order)
            band = q.get("band") or ["?", "?"]
            return (f"belo cotiza: cambias {give} por {get} (precio {Decimal(q['price']):.4f} soles por USDT; el precio público de "
                    f"belo está entre {Decimal(band[0]):.4f} y {Decimal(band[1]):.4f}); la cotización vence a las "
                    f"{local_hhmm(order.expires_at, tz)}. Si apruebas, belo te pide confirmar en su app: la aprobación es "
                    "allí, no en Elo.")
        paid = "; ".join(" ".join(f"{v}" for v in d.values()) for d in q.get("debits", []))
        rate = q.get("exchange_rate")
        parts = [f"belo cotiza {_usdt(order.amount_minor)} a «{order.address}»: "
                 f"comisión {q['fee']} USDT" + (f", cambio {rate}" if rate else "") + (f", se descuenta {paid}" if paid else "")
                 + f"; la cotización vence a las {local_hhmm(order.expires_at, tz)}"]
        parts.append("Si apruebas, belo te pide confirmar en su app: el código y la aprobación son allí, no en Elo.")
        return ". ".join(parts) + "."

    def quote_text(self, intent_id: str) -> str:
        order = self._store.order_for_intent(intent_id)
        return self._quote_line(order, order.space_id) if order else ""

    def intent_text(self, intent_id: str, status: str) -> str:
        """La frase de un CAMBIO de moneda según el estado de su intención (la de una transferencia es la de siempre)."""
        o = self._store.order_for_intent(intent_id)
        if o is None or o.kind != "swap":
            return ""
        give, get = _legs_text(o)
        what = f"el cambio de {give} por {get}"
        if status == "pending_approval":
            approval = self._ledger.approval_for_intent(intent_id)
            until = ""
            if approval is not None:
                tz = self._ledger.space(o.space_id)["timezone"]
                until = f" antes de las {local_hhmm(parse_iso(approval['expires_at']), tz)}"
            return f"Armé {what} que pediste. Nada sale sin tu OK; si no respondes{until}, no se hace."
        return {"unknown": f"Aún no sé si salió {what}; lo cuento como gastado hasta confirmarlo.",
                "executing": f"Aún no sé si salió {what}; lo cuento como gastado hasta confirmarlo.",
                "executed": f"Cambié {give} por {get}, como pediste y aprobaste tú.",
                "failed": f"No se hizo {what}.",
                "rejected": f"No hice {what}: elegiste «No enviar». La reserva quedó libre.",
                "expired": f"No hice {what}: pasó el plazo sin tu OK. La reserva quedó libre."}.get(status, "")

    def followup_text(self, intent_id: str) -> str:
        o = self._store.order_for_intent(intent_id)
        if o is None:
            return ""
        tz = self._ledger.space(o.space_id)["timezone"]
        swap = o.kind == "swap"
        noun, it, spent = ("el cambio", "lo", "gastado") if swap else ("la transferencia", "la", "gastada")
        if o.closed == "succeeded":
            return f"belo confirmó {noun}."
        if o.closed == "failed":
            why = {"APPROVAL_REJECTED": "rechazaste la aprobación en belo", "APPROVAL_EXPIRED": "venció la aprobación en belo"}
            return f"belo no {it} ejecutó: {why.get(o.closed_code or '', 'la rechazó' if not swap else 'lo rechazó')}. No se descontó nada."
        if o.expired_before_confirm:
            return "La cotización venció antes de confirmarla: no se envió nada. Repite la orden para pedir otra."
        if o.not_sent_code is not None:
            return "No pude pedirle a belo que la confirme: no se envió nada."
        if not o.started:
            return ""
        if o.review_url:
            return f"Revisa y confirma {noun} en belo: {o.review_url} . Hasta que belo confirme, {it} cuento como {spent}."
        if o.ack_state == "awaiting_approval":
            until = f" antes de las {local_hhmm(o.approval_expires_at, tz)}" if o.approval_expires_at else ""
            return (f"Aprueba en tu app de belo (te llegó una notificación){until}. "
                    f"Hasta que belo confirme, {it} cuento como {spent}.")
        return f"Aún no sé si salió: belo no respondió. {it.capitalize()} cuento como {spent} hasta confirmarlo."

    # ------------------------------------------------------------------ 4. confirmar (una sola vez)
    async def execute(self, space_id: str, idempotency_key: str) -> OperationReceipt:
        order = self._store.order_for_key(idempotency_key)
        if order is None or order.space_id != space_id:
            return _failed("NO_QUOTE")
        if order.started:
            return _unknown(order, "CONFIRM_ALREADY_STARTED")        # jamás se vuelve a confirmar
        # Esperar el candado tiene tope propio: si vence, el confirm NO empezó (nada se escribió ni se envió) y se dice así,
        # en vez de dejar que el tope del ejecutor la deje `unknown` sin inicio.
        lock = self._space_lock(order.space_id)
        try:
            await asyncio.wait_for(lock.acquire(), LOCK_WAIT_S)
        except (asyncio.TimeoutError, TimeoutError):
            return _failed("BUSY")
        try:
            order = self._store.order(order.ref)
            now = self._clock()
            if order.started:
                return _unknown(order, "CONFIRM_ALREADY_STARTED")
            refusal = self._refuse_at_execution(order, now)
            if refusal is not None:
                if refusal == "PREVIEW_EXPIRED":
                    self._store.append(order.ref, order.space_id, "expired_before_confirm", {}, now)
                return _failed(refusal)
            self._store.append(order.ref, order.space_id, "confirm_started", {}, now)     # antes de llamar a belo
            self._in_flight.add(order.ref)
            try:
                confirm = self._client.confirm_swap if order.kind == "swap" else self._client.confirm
                ack = await confirm(space_id=order.space_id, transaction_id=order.transaction_id)
            except WriteNotSent as exc:                       # no salió nada: se descarta con certeza
                self._store.append(order.ref, order.space_id, "confirm_not_sent", {"code": exc.code}, self._clock())
                return _failed(exc.code)
            except Exception as exc:  # noqa: BLE001 — salió o no: no se sabe; cuenta como gastado y se reconcilia
                log.warning("transfer_confirm_ambiguous type=%s", type(exc).__name__)
                self._store.append(order.ref, order.space_id, "confirm_result",
                                   {"state": "unknown", "code": type(exc).__name__[:40]}, self._clock())
                return _unknown(order, "TRANSPORT_ERROR")
            finally:
                self._in_flight.discard(order.ref)
            return self._apply_ack(order, ack)
        finally:
            lock.release()

    def _refuse_at_execution(self, order: TransferOrder, now: datetime) -> str | None:
        """Las reglas duras se vuelven a comprobar justo antes de confirmar: el mundo cambió desde la cotización."""
        if not self._can(order):
            return "SWAP_OFF" if order.kind == "swap" else "TRANSFER_OFF"
        cap_minor = SWAP_CAP_MINOR if order.kind == "swap" else self._transfer_cap
        if cap_minor is not None and order.amount_minor > cap_minor:
            return "OVER_CAP"
        if self._kill():
            return "KILL_SWITCH"
        if cap_minor is not None and self._store.spent_minor(order.space_id, now, kind=order.kind) + order.amount_minor > cap_minor:
            return "DAILY_CAP"
        if order.expires_at is None or order.expires_at - now <= CONFIRM_MARGIN:
            return "PREVIEW_EXPIRED"
        return None

    def _apply_ack(self, order: TransferOrder, ack: ConfirmAck) -> OperationReceipt:
        now = self._clock()
        self._store.append(order.ref, order.space_id, "confirm_result", {
            "state": ack.state, "code": ack.code, "review_url": ack.review_url,
            "approval_expires_at": iso(ack.approval_expires_at) if ack.approval_expires_at else None}, now)
        if ack.state == "success":
            self._store.append(order.ref, order.space_id, "closed", {"outcome": "succeeded"}, now)
            minor, currency = _received(order)
            return OperationReceipt("succeeded", order.transaction_id, minor, currency, None, None,
                                    {"stage": "confirm_success"})
        if ack.state == "failed":
            self._store.append(order.ref, order.space_id, "closed", {"outcome": "failed", "code": ack.code}, now)
            return OperationReceipt("failed", order.transaction_id, None, None, None, "PROVIDER_REJECTED",
                                    {"stage": "confirm_failed"})
        return _unknown(order, {"awaiting_approval": "AWAITING_APPROVAL", "link": "REVIEW_LINK",
                                "pending": "SETTLING"}.get(ack.state, "UNRECOGNIZED_STATUS"))

    # ------------------------------------------------------------------ 5. seguir hasta el cierre
    async def poll_open(self) -> int:
        """Lee `get_transaction` de lo abierto y anota el cierre. Solo lectura de belo: no depende del kill switch. Devuelve
        cuántas órdenes revisó. Un fallo en una no frena a las demás."""
        now = self._clock()
        opened = [o for s in self._store.open_space_ids() for o in self._store.open_orders(s, now)
                  if o.ref not in self._in_flight]
        for order in opened:
            try:
                await self._poll_one(order)
            except Exception as exc:  # noqa: BLE001 — solo el tipo al log
                log.warning("transfer_poll_failed type=%s", type(exc).__name__)
        return len(opened)

    async def _poll_one(self, order: TransferOrder) -> None:
        if not order.transaction_id:
            return
        state = await self._client.get_transaction(space_id=order.space_id, transaction_id=order.transaction_id)
        if state.status == "success":
            self._close(order, "succeeded", None)
        elif state.status == "failed":
            code = {"rejected": "APPROVAL_REJECTED", "expired": "APPROVAL_EXPIRED"}.get(state.approval or "", state.code or "FAILED")
            self._close(order, "failed", code)
        # awaiting_approval / pending / unknown: sigue abierta y cuenta como gastada

    def _close(self, order: TransferOrder, outcome: str, code: str | None) -> None:
        now = self._clock()
        self._store.append(order.ref, order.space_id, "closed", {"outcome": outcome, "code": code}, now)
        if order.intent_id is None:
            return
        start = self._ledger.start_for_intent(order.intent_id)
        if start is None:
            return
        minor, currency = _received(order)
        rail = {"token": currency, "network": "belo", "simulated": False, "quote": None}
        try:
            self._ledger.insert_result(
                start_id=start["id"], outcome=outcome, provider_ref=order.transaction_id,
                received_minor=minor if outcome == "succeeded" else None,
                received_currency=currency if outcome == "succeeded" else None,
                error_code=None if outcome == "succeeded" else (code or "FAILED"), rail=rail,
                raw={"stage": "reconciled", "approval": code}, now=now)
        except RuntimeError:
            pass          # ya había un resultado definitivo: la primera palabra gana


def _debits_match(q: TransferQuote) -> bool:
    """Lo que belo dice que se descuenta debe sumar EXACTAMENTE monto + comisión, en USDT. Sin débitos, con uno ilegible, con
    otra moneda o con otra suma, la cotización no sirve: no se puede comprobar contra qué saldo se pagaría."""
    if not q.debits:
        return False
    total = Decimal(0)
    for item in q.debits:
        raw = next((item[k] for k in ("amount", "value", "total") if k in item), None)
        try:
            amount = Decimal(str(raw).strip())
        except (InvalidOperation, ValueError):
            return False
        currency = next((item[k] for k in ("currency", "asset", "symbol") if k in item), None)
        if not amount.is_finite() or amount < 0 or (currency is not None and currency.strip().upper() != "USDT"):
            return False
        total += amount
    return total == q.amount + q.fee


def _legs_text(order: TransferOrder) -> tuple[str, str]:
    """(lo que se da, lo que se recibe) de un cambio, con su moneda: «1.00 USDT», «3.45 PERt»."""
    q = order.quote
    usdt, pen = f"{Decimal(q['usdt']):.2f} USDT", f"{Decimal(q['pen']):.2f} PERt"
    return (usdt, pen) if q["direction"] == "USDT_TO_PEN" else (pen, usdt)


def _received(order: TransferOrder) -> tuple[int, str]:
    """Lo que la persona recibe, en centavos de la moneda recibida: en una transferencia, los USDT; en un cambio, la otra pata."""
    if order.kind != "swap":
        return order.amount_minor, "USDT"
    q = order.quote
    got, currency = (q["pen"], "PERt") if q["direction"] == "USDT_TO_PEN" else (q["usdt"], "USDT")
    return int((Decimal(got) * 100).to_integral_value(rounding=ROUND_DOWN)), currency


def _usdt(minor: int) -> str:
    return f"{Decimal(minor) / 100:.2f} USDT"


def _new_ref() -> str:
    return uuid.uuid4().hex


def _failed(code: str) -> OperationReceipt:
    """Nada salió hacia belo: se sabe con certeza (lo decidió Elo antes de confirmar, o la llamada no se envió)."""
    return OperationReceipt("failed", None, None, None, None, code, {"stage": "not_sent"})


def _unknown(order: TransferOrder, code: str) -> OperationReceipt:
    return OperationReceipt("unknown", order.transaction_id or None, None, None, None, code, {"stage": code.lower()})
