"""Servicio de movimientos reales: decidir -> iniciar -> código -> sondeo -> conciliación.

Reglas que esta clase hace cumplir (ADR-0002):
- Doble firma: la persona aprueba el `proposal_sha256` exacto en la web (firma 1); el código del correo de belo es la
  firma 2. Nada de este camino lo dispara el LLM, Telegram ni un agente.
- Una escritura se envía UNA vez. Ninguna ruta de este archivo reintenta `initiate_deposit` ni `confirm`.
- Todo lo posterior al start que belo no haya cerrado cuenta como gastado y bloquea el siguiente movimiento.
- El interruptor global se relee antes de CADA efecto: en la transacción del start, justo antes de llamar a belo y
  antes de enviar el código.
- El código del correo pasa por memoria hacia `confirm` y no se escribe en ningún sitio.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from apoyo.belo_write.port import VaultInfo, VaultWriter, WriteNotSent
from apoyo.domain import business_month, iso, month_bounds_utc, parse_iso
from apoyo.vault_contract import (
    CODE_RE,
    MAX_CODE_ATTEMPTS,
    SourceOption,
    VaultMoveError,
    VaultMovesOverview,
    VaultMoveView,
    VaultOption,
)

from .link import WriteLink
from .policy import (
    SUPPORTED_CURRENCIES,
    Limits,
    MoveFacts,
    PolicyState,
    SourceFacts,
    Verdict,
    evaluate_vault_move,
    scope_allowed,
)
from .ports import BalanceSource, SourceReader, minor_to_decimal
from .state import Derived, derive_from_store
from .store import Duplicate, MovesStore

log = logging.getLogger("apoyo.vault_moves")

PROPOSAL_TTL = timedelta(minutes=15)
INITIATE_DEADLINE_S = 60.0
POLL_STAGES = ((timedelta(minutes=10), 10), (timedelta(hours=1), 60), (timedelta(hours=24), 600))   # (edad, espera s)

_MESSAGES = {
    "VAULT_MOVES_DISABLED": "Mover dinero real no está habilitado para esta cuenta.",
    "GLOBAL_KILL_SWITCH": "El interruptor general está activo: no se mueve dinero.",
    "PAUSED": "Tu espacio está en pausa.",
    "VAULT_MOVES_PAUSED": "Los movimientos reales están en pausa hasta que se revise una discrepancia.",
    "WRITE_LINK_MISSING": "Falta el vínculo de escritura con belo (o venció).",
    "WRITE_SCOPE_NOT_ALLOWED": "El vínculo de escritura trae permisos de más.",
    "SOURCE_NOT_EXECUTED_SAVINGS": "Ese ahorro no se puede mover: no es un ahorro vigente de tu corte.",
    "SOURCE_BEFORE_WRITE_LINK": "Ese ahorro es anterior al vínculo de escritura: solo se mueven los nuevos.",
    "SOURCE_ALREADY_MOVED": "Ese ahorro ya tiene un movimiento.",
    "VAULT_NOT_PINNED": "Elige primero la alcancía de destino.",
    "VAULT_NOT_FOUND_NOW": "No encuentro esa alcancía ahora en belo.",
    "VAULT_CURRENCY_NOT_SUPPORTED": "Solo se mueve a alcancías en USDT o USDC.",
    "PROPOSAL_CHANGED": "La propuesta cambió: revísala de nuevo antes de aprobar.",
    "INVALID_AMOUNT": "El monto no es válido.",
    "OVER_FIRST_TIME_CAP": "Supera el monto de la primera vez.",
    "OVER_PER_MOVE_CAP": "Supera el tope por movimiento.",
    "OVER_DAILY_CAP": "Supera el tope de 24 horas.",
    "OVER_MONTHLY_CAP": "Supera el tope del mes.",
    "MOVE_IN_FLIGHT": "Hay otro movimiento en curso o sin confirmar.",
    "BALANCE_UNKNOWN": "No pude leer tu saldo real de belo.",
    "INSUFFICIENT_BALANCE": "Tu saldo en esa moneda no alcanza.",
}


@dataclass(frozen=True)
class VaultConfig:
    enabled: bool
    space_id: str
    limits: Limits
    code_window: timedelta
    policy_version: str


@dataclass(frozen=True)
class _External:
    """Lo que se lee de fuera ANTES de abrir la transacción (nunca se hace E/S de red dentro de ella)."""

    vault: VaultInfo | None
    vault_listed: bool
    balance_minor: int | None


def proposal_sha(*, space_id: str, source_intent_id: str, pinned_vault_id: str, vault_ref: str, currency: str,
                 source_amount_minor: int, amount_minor: int, first_time: bool, policy_version: str) -> str:
    body = json.dumps({"space_id": space_id, "source_intent_id": source_intent_id, "pinned_vault_id": pinned_vault_id,
                       "vault_ref": vault_ref, "currency": currency, "source_amount_minor": source_amount_minor,
                       "amount_minor": amount_minor, "first_time": first_time, "policy_version": policy_version},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def poll_wait_s(age: timedelta) -> int | None:
    """Espera creciente entre sondeos de un movimiento abierto; None = pasadas 24 h ya solo lo resuelve el operador."""
    for limit, wait in POLL_STAGES:
        if age < limit:
            return wait
    return None


class VaultMoveService:
    def __init__(self, *, store: MovesStore, writer: VaultWriter, sources: SourceReader, balances: BalanceSource,
                 link: WriteLink, config: VaultConfig, clock: Callable[[], datetime], kill_switch_file: str) -> None:
        self.store, self.writer, self.sources, self.balances, self.link = store, writer, sources, balances, link
        self.cfg, self._clock, self._kill_file = config, clock, kill_switch_file
        self._locks: dict[str, asyncio.Lock] = {}
        self._reconcile_at: dict[str, datetime] = {}

    # ------------------------------------------------------------------------------------------ acceso
    def enabled_for(self, space_id: str, kind: str) -> bool:
        return self.cfg.enabled and kind == "owner" and space_id == self.cfg.space_id

    def can_write_deposit(self, space_id: str, kind: str) -> bool:
        """Capacidad `write_vault_deposit`: la función está encendida para el espacio Y hay un vínculo de escritura vigente
        con el permiso de alcancías (un vínculo importado con `--discovery` no lo trae)."""
        return (self.enabled_for(space_id, kind) and self.link.present(space_id) and not self.link.expired(space_id)
                and scope_allowed(self.link.scope(space_id)))

    def _require_enabled(self, space_id: str) -> None:
        kind = self.sources.space_kind(space_id)
        if kind is None or not self.enabled_for(space_id, kind):
            raise VaultMoveError(404, "NOT_FOUND", "No disponible.")

    def _kill(self) -> bool:
        return Path(self._kill_file).exists()

    def _lock(self, move_id: str) -> asyncio.Lock:
        return self._locks.setdefault(move_id, asyncio.Lock())

    # ------------------------------------------------------------------------------------------ lecturas externas
    async def _external(self, space_id: str, vault_ref: str | None, currency: str | None) -> _External:
        vault, listed = None, False
        if vault_ref is not None:
            try:
                vaults = await self.writer.list_vaults()
            except Exception:  # noqa: BLE001 — belo no respondió: la alcancía «no aparece ahora» y no se mueve nada
                vaults = None
            listed = vaults is not None
            vault = next((v for v in vaults or [] if v.vault_ref == vault_ref), None)
        balance = None
        if currency in SUPPORTED_CURRENCIES:
            balance = await self.balances.balance_minor(space_id, currency)
        return _External(vault, listed, balance)

    # ------------------------------------------------------------------------------------------ estado desde el registro
    def _derive(self, move) -> Derived:
        return derive_from_store(self.store, move, self._clock())

    def _policy_state(self, *, space_id: str, move, source_intent_id: str, ext: _External,
                      approved_sha: str | None) -> PolicyState:
        """Se llama DENTRO de `tx()`: los topes y el «en vuelo» salen del registro en cada evaluación."""
        now = self._clock()
        tz = self.sources.timezone(space_id)
        month_start, month_end = month_bounds_utc(business_month(now, tz), tz)
        day_ago = iso(now - timedelta(hours=24))
        spent_24h = spent_month = reconciled = 0
        in_flight = False
        for m in self.store.moves(space_id):
            if move is not None and m["id"] == move["id"]:
                continue
            d = self._derive(m)
            if d.status == "reconciled":
                reconciled += 1
            if d.in_flight:
                in_flight = True
            if not d.counts_as_spent:
                continue
            started = self.store.start(m["id"])["started_at"]
            if started > day_ago:
                spent_24h += m["amount_minor"]
            if month_start <= started < month_end:
                spent_month += m["amount_minor"]
        pin = self.store.latest_pin(space_id)
        existing = self.store.move_by_source(source_intent_id)
        genesis = self.store.genesis_at(space_id)
        return PolicyState(
            enabled=self.cfg.enabled, enabled_space_id=self.cfg.space_id, kill_switch=self._kill(),
            space_paused=self.sources.space_paused(space_id), moves_paused=self.store.is_paused(space_id),
            link_present=self.link.present(space_id), link_scope=self.link.scope(space_id),
            link_expired=self.link.expired(space_id),
            genesis_at=parse_iso(genesis) if genesis else None,
            source=self.sources.source(space_id, source_intent_id),
            source_moved_by_other=existing is not None and (move is None or existing["id"] != move["id"]),
            pinned_vault_id=pin["id"] if pin else None, pinned_currency=pin["currency"] if pin else None,
            vault_found_now=ext.vault is not None, vault_currency_now=ext.vault.currency if ext.vault else None,
            approved_sha256=approved_sha, in_flight_other=in_flight, balance_minor=ext.balance_minor,
            reconciled_count=reconciled, spent_24h_minor=spent_24h, spent_month_minor=spent_month)

    # ------------------------------------------------------------------------------------------ vistas
    def _view(self, move, d: Derived | None = None) -> VaultMoveView:
        d = d or self._derive(move)
        pin = self.store.pin(move["pinned_vault_id"])
        blocked = self.store.latest_verdict(move["id"], "pre_initiate")
        codes: tuple[str, ...] = ()
        if d.status == "blocked" and blocked is not None:
            codes = tuple(json.loads(blocked["codes_json"]))
        code_mode = d.second_factor == "code_in_elo"
        return VaultMoveView(
            id=move["id"], status=d.status, source_intent_id=move["source_intent_id"],
            amount_minor=move["amount_minor"], source_amount_minor=move["source_amount_minor"],
            currency=move["currency"], vault_label=pin["label"] if pin else "", first_time=bool(move["first_time"]),
            proposal_sha256=move["proposal_sha256"], expires_at=move["expires_at"],
            second_factor=d.second_factor if d.status == "awaiting_code" else None,
            code_window_ends_at=iso(d.code_window_ends_at) if d.code_window_ends_at and d.status == "awaiting_code" else None,
            code_attempts_left=max(0, MAX_CODE_ATTEMPTS - d.code_attempts_used) if code_mode else 0,
            reason_code=d.reason_code, codes=codes)

    def _own_move(self, space_id: str, move_id: str):
        move = self.store.move(move_id) if isinstance(move_id, str) and len(move_id) <= 64 else None
        if move is None or move["space_id"] != space_id:
            raise VaultMoveError(404, "NOT_FOUND", "No disponible.")
        return move

    def _block(self, verdict: Verdict) -> VaultMoveError:
        return VaultMoveError(409, verdict.primary_code, _MESSAGES.get(verdict.primary_code, "No se puede mover ahora."),
                              verdict.codes)

    def _option(self, v: VaultInfo, pinned_ref: str | None) -> VaultOption:
        return VaultOption(v.vault_ref, v.label, v.currency, v.balance_minor, v.vault_ref == pinned_ref)

    # ------------------------------------------------------------------------------------------ alcancías
    async def list_vaults(self, space_id: str) -> tuple[VaultOption, ...]:
        self._require_enabled(space_id)
        pin = self.store.latest_pin(space_id)
        try:
            vaults = await self.writer.list_vaults()
        except Exception:  # noqa: BLE001
            vaults = None
        if vaults is None:
            raise VaultMoveError(502, "BELO_UNAVAILABLE", "No pude leer tus alcancías ahora.")
        return tuple(self._option(v, pin["vault_ref"] if pin else None) for v in vaults
                     if v.currency in SUPPORTED_CURRENCIES)

    async def pin_vault(self, space_id: str, vault_ref: str, session_id: str) -> tuple[VaultOption, ...]:
        self._require_enabled(space_id)
        try:
            vaults = await self.writer.list_vaults()
        except Exception:  # noqa: BLE001
            vaults = None
        vault = next((v for v in vaults or [] if v.vault_ref == vault_ref), None)
        if vault is None:
            raise VaultMoveError(409, "VAULT_NOT_FOUND_NOW", _MESSAGES["VAULT_NOT_FOUND_NOW"])
        if vault.currency not in SUPPORTED_CURRENCIES:
            raise VaultMoveError(409, "VAULT_CURRENCY_NOT_SUPPORTED", _MESSAGES["VAULT_CURRENCY_NOT_SUPPORTED"])
        with self.store.tx():
            self.store.add_pin(space_id, vault.vault_ref, vault.currency, vault.label, session_id, self._clock())
        return tuple(self._option(v, vault.vault_ref) for v in vaults if v.currency in SUPPORTED_CURRENCIES)

    # ------------------------------------------------------------------------------------------ resumen para el corte
    def _amounts(self, source_minor: int, reconciled: int) -> tuple[int, bool]:
        first = reconciled < self.cfg.limits.first_time_count
        cap = self.cfg.limits.first_time_cap_minor if first else self.cfg.limits.per_move_cap_minor
        return min(source_minor, cap), first

    async def overview(self, space_id: str) -> VaultMovesOverview:
        self._require_enabled(space_id)
        pin = self.store.latest_pin(space_id)
        genesis = self.store.genesis_at(space_id)
        genesis_dt = parse_iso(genesis) if genesis else None
        moves = self.store.moves(space_id)
        derived = {m["id"]: self._derive(m) for m in moves}
        reconciled = sum(1 for d in derived.values() if d.status == "reconciled")
        by_source = {m["source_intent_id"]: m["id"] for m in moves}
        sources = []
        if self.link.present(space_id) and genesis_dt is not None:
            for intent_id, facts in self.sources.eligible(space_id):
                if facts.created_at <= genesis_dt:
                    continue
                amount, first = self._amounts(facts.amount_minor, reconciled)
                sources.append(SourceOption(intent_id, facts.amount_minor, amount, pin["currency"] if pin else "USDT",
                                            first, by_source.get(intent_id)))
        views = tuple(self._view(m, derived[m["id"]]) for m in reversed(moves))
        options = (VaultOption(pin["vault_ref"], pin["label"], pin["currency"], None, True),) if pin else ()
        return VaultMovesOverview(self.link.present(space_id) and not self.link.expired(space_id), options,
                                  tuple(sources), views, self.store.is_paused(space_id),
                                  self.cfg.limits.per_move_cap_minor, self.cfg.limits.first_time_cap_minor)

    # ------------------------------------------------------------------------------------------ propuesta
    async def propose(self, space_id: str, source_intent_id: str) -> VaultMoveView:
        self._require_enabled(space_id)
        pin = self.store.latest_pin(space_id)
        ext = await self._external(space_id, pin["vault_ref"] if pin else None, pin["currency"] if pin else None)
        now = self._clock()
        with self.store.tx():
            state = self._policy_state(space_id=space_id, move=None, source_intent_id=source_intent_id, ext=ext,
                                       approved_sha=None)
            src = state.source
            amount, first = self._amounts(src.amount_minor if src else 0, state.reconciled_count)
            facts = MoveFacts(space_id, source_intent_id, src.amount_minor if src else 0, amount,
                              pin["currency"] if pin else "", pin["id"] if pin else None, "")
            verdict = evaluate_vault_move(facts, state, self.cfg.limits, now, "proposal")
            if verdict.outcome == "blocked":
                raise self._block(verdict)
            sha = proposal_sha(space_id=space_id, source_intent_id=source_intent_id, pinned_vault_id=pin["id"],
                               vault_ref=pin["vault_ref"], currency=pin["currency"], source_amount_minor=src.amount_minor,
                               amount_minor=amount, first_time=first, policy_version=self.cfg.policy_version)
            try:
                move_id = self.store.insert_move(
                    space_id=space_id, source_intent_id=source_intent_id, pinned_vault_id=pin["id"],
                    source_amount_minor=src.amount_minor, amount_minor=amount, currency=pin["currency"],
                    first_time=first, proposal_sha256=sha, policy_version=self.cfg.policy_version, now=now,
                    expires_at=now + PROPOSAL_TTL)
            except Duplicate:
                raise VaultMoveError(409, "SOURCE_ALREADY_MOVED", _MESSAGES["SOURCE_ALREADY_MOVED"]) from None
            self.store.insert_verdict(move_id=move_id, stage="proposal", outcome="allowed", primary_code="OK", codes=(),
                                      state=verdict.state, now=now)
        return self._view(self.store.move(move_id))

    # ------------------------------------------------------------------------------------------ firma 1
    async def decide(self, space_id: str, move_id: str, decision: Literal["approve", "reject"],
                     proposal_sha256: str, session_id: str) -> VaultMoveView:
        self._require_enabled(space_id)
        move = self._own_move(space_id, move_id)
        if proposal_sha256 != move["proposal_sha256"]:
            raise VaultMoveError(409, "PROPOSAL_CHANGED", _MESSAGES["PROPOSAL_CHANGED"])
        now = self._clock()
        if decision == "reject":
            try:
                with self.store.tx():
                    self.store.insert_decision(move_id=move_id, decision="rejected", decided_by="user",
                                               session_id=session_id, proposal_sha256=proposal_sha256, now=now)
            except Duplicate:
                raise VaultMoveError(409, "ALREADY_DECIDED", "Esta propuesta ya tiene una decisión.") from None
            return self._view(move)
        if iso(now) > move["expires_at"]:
            with self.store.tx():
                if self.store.decision(move_id) is None:
                    self.store.insert_decision(move_id=move_id, decision="expired", decided_by="system_ttl",
                                               session_id=None, proposal_sha256=move["proposal_sha256"], now=now)
            raise VaultMoveError(409, "PROPOSAL_EXPIRED", "La propuesta venció sin tu OK. Pide una nueva.")
        pin = self.store.pin(move["pinned_vault_id"])
        latest = self.store.latest_pin(space_id)
        # La lectura fresca va por la alcancía FIJADA AHORA: si cambió, la política lo marca como PROPOSAL_CHANGED.
        ext = await self._external(space_id, (latest or pin)["vault_ref"], move["currency"])
        facts = MoveFacts(space_id, move["source_intent_id"], move["source_amount_minor"], move["amount_minor"],
                          move["currency"], move["pinned_vault_id"], move["proposal_sha256"])
        try:
            with self.store.tx():                               # BEGIN IMMEDIATE: una sola decisión, un solo start
                started, verdict = self._decide_approve(move, facts, ext, proposal_sha256, session_id, space_id)
        except Duplicate:
            raise VaultMoveError(409, "ALREADY_DECIDED", "Esta propuesta ya tiene una decisión.") from None
        if not started:                                         # la decisión y el veredicto ya quedaron registrados
            raise self._block(verdict)
        await self._initiate(move)
        return self._view(self.store.move(move_id))

    def _decide_approve(self, move, facts: MoveFacts, ext: _External, proposal_sha256: str, session_id: str,
                        space_id: str) -> tuple[bool, Verdict]:
        """Dentro de `tx()`: decisión, veredicto previo y start en un solo paso atómico. True si quedó iniciado."""
        move_id = move["id"]
        if self.store.decision(move_id) is not None:
            raise VaultMoveError(409, "ALREADY_DECIDED", "Esta propuesta ya tiene una decisión.")
        now = self._clock()
        state = self._policy_state(space_id=space_id, move=move, source_intent_id=move["source_intent_id"],
                                   ext=ext, approved_sha=proposal_sha256)
        verdict = evaluate_vault_move(facts, state, self.cfg.limits, now, "pre_initiate")
        vstate = {**verdict.state, "vault_balance_before_minor": ext.vault.balance_minor if ext.vault else None}
        self.store.insert_decision(move_id=move_id, decision="approved", decided_by="user", session_id=session_id,
                                   proposal_sha256=proposal_sha256, now=now)
        verdict_id = self.store.insert_verdict(move_id=move_id, stage="pre_initiate", outcome=verdict.outcome,
                                               primary_code=verdict.primary_code, codes=verdict.codes, state=vstate,
                                               now=now)
        if verdict.outcome == "blocked":
            return False, verdict
        self.store.insert_start(move_id=move_id, space_id=space_id, verdict_id=verdict_id,
                                idempotency_key=f"elo-{move_id}", now=now)
        return True, verdict

    async def _initiate(self, move) -> None:
        """Una sola llamada. Desde aquí el movimiento ya cuenta como gastado: todo resultado se registra."""
        move_id = move["id"]
        if self._kill():                                        # justo antes de llamar a belo
            self.store.add_event(move_id, "initiate_result", now=self._clock(), provider_status="failed",
                                 error_code="GLOBAL_KILL_SWITCH", detail={"sent": False})
            return
        pin = self.store.pin(move["pinned_vault_id"])
        try:
            async with asyncio.timeout(INITIATE_DEADLINE_S):
                res = await self.writer.initiate_deposit(
                    vault_ref=pin["vault_ref"], amount=minor_to_decimal(move["amount_minor"]),
                    currency=move["currency"], idempotency_key=f"elo-{move_id}")
        except WriteNotSent as exc:                             # certeza: no salió nada
            self.store.add_event(move_id, "initiate_result", now=self._clock(), provider_status="failed",
                                 error_code=exc.code, detail={"sent": False})
            return
        except asyncio.CancelledError:
            self.store.add_event(move_id, "initiate_result", now=self._clock(), provider_status="unknown",
                                 error_code="CANCELLED", detail={"sent": True})
            raise
        except Exception as exc:  # noqa: BLE001 — timeout, red o error del adaptador: ambiguo, nunca `failed`
            self.store.add_event(move_id, "initiate_result", now=self._clock(), provider_status="unknown",
                                 error_code=type(exc).__name__[:60], detail={"sent": True})
            return
        now = self._clock()
        status, code, window = res.provider_status, res.error_code, None
        if res.outcome == "unknown":
            status = "unknown"
        if status == "awaiting_code":
            if res.operation_ref is None:
                status, code = "unknown", "NO_OPERATION_REF"
            else:
                window = min([now + self.cfg.code_window] + ([res.expires_at] if res.expires_at else []))
        self.store.add_event(
            move_id, "initiate_result", now=now, provider_ref=res.operation_ref, provider_status=status, error_code=code,
            detail={"sent": True, "outcome": res.outcome, "second_factor": res.second_factor,
                    "second_factor_absent": res.outcome == "accepted" and res.second_factor == "none",
                    "code_window_ends_at": iso(window) if window else None, "raw": res.raw_sanitized})

    # ------------------------------------------------------------------------------------------ firma 2 (variante A)
    async def submit_code(self, space_id: str, move_id: str, code: str) -> VaultMoveView:
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            raise VaultMoveError(422, "INVALID_CODE_FORMAT", "El código son de 4 a 10 dígitos.")
        self._require_enabled(space_id)
        move = self._own_move(space_id, move_id)
        async with self._lock(move_id):
            with self.store.tx():
                d = self._derive(move)
                if d.status == "unknown" and d.reason_code == "CODE_WINDOW_CLOSED":
                    raise VaultMoveError(409, "CODE_WINDOW_CLOSED", "La ventana para el código se cerró.")
                if d.status != "awaiting_code" or d.second_factor != "code_in_elo" or not d.operation_ref:
                    raise VaultMoveError(409, "NOT_AWAITING_CODE", "Este movimiento no espera un código.")
                if self._kill():                                # antes de enviar el código
                    raise VaultMoveError(409, "GLOBAL_KILL_SWITCH", _MESSAGES["GLOBAL_KILL_SWITCH"])
                if d.code_attempts_used >= MAX_CODE_ATTEMPTS:
                    raise VaultMoveError(409, "CODE_ATTEMPTS_EXHAUSTED", "Ya usaste los 3 intentos.")
                now = self._clock()
                # Queda registrado que hubo un envío (jamás el código): sin respuesta, el estado es ambiguo.
                self.store.add_event(move_id, "code_submitted", now=now, provider_ref=d.operation_ref,
                                     provider_status="unknown", detail={"attempt": d.code_attempts_used + 1})
            try:
                res = await self.writer.confirm(operation_ref=d.operation_ref, code=code)
            except WriteNotSent as exc:
                self.store.add_event(move_id, "confirm_result", now=self._clock(), provider_ref=d.operation_ref,
                                     provider_status="awaiting_code", error_code=exc.code, detail={"sent": False})
            except asyncio.CancelledError:
                self.store.add_event(move_id, "confirm_result", now=self._clock(), provider_ref=d.operation_ref,
                                     provider_status="unknown", error_code="CANCELLED", detail={"sent": True})
                raise
            except Exception as exc:  # noqa: BLE001 — sin eco del mensaje: podría contener el código
                self.store.add_event(move_id, "confirm_result", now=self._clock(), provider_ref=d.operation_ref,
                                     provider_status="unknown", error_code=type(exc).__name__[:60],
                                     detail={"sent": True})
            else:
                self.store.add_event(move_id, "confirm_result", now=self._clock(), provider_ref=d.operation_ref,
                                     provider_status=res.provider_status, error_code=res.error_code,
                                     detail={"sent": True, "raw": res.raw_sanitized})
        return self._view(self.store.move(move_id))

    # ------------------------------------------------------------------------------------------ sondeo y conciliación
    async def get(self, space_id: str, move_id: str) -> VaultMoveView:
        self._require_enabled(space_id)
        move = self._own_move(space_id, move_id)
        await self._maybe_poll(move)
        return self._view(self.store.move(move_id))

    async def poll_open(self) -> int:
        """Sondea los movimientos abiertos del espacio habilitado, sin esperar a que alguien abra la web (lo llama el
        scheduler en cada vuelta). Cada movimiento respeta su propia espera creciente y el tope de 24 h de `poll_wait_s`:
        las vueltas del scheduler que caen antes de la espera no llaman a belo. Un fallo en uno no frena a los demás.
        Devuelve cuántos movimientos revisó."""
        if not self.cfg.enabled:
            return 0
        moves = self.store.moves(self.cfg.space_id)
        for move in moves:
            try:
                await self._maybe_poll(move)
            except Exception as exc:  # noqa: BLE001 — solo el tipo al log: nada del cuerpo ni del código
                log.warning("vault_poll_failed type=%s", type(exc).__name__)
        return len(moves)

    async def _maybe_poll(self, move) -> None:
        d = self._derive(move)
        if not d.started or not d.operation_ref:
            return
        now = self._clock()
        if d.status == "succeeded":
            await self._reconcile(move, now)
            return
        window_over = d.code_window_ends_at is not None and now > d.code_window_ends_at
        by_belo = d.second_factor == "approve_in_belo"
        needs = d.status in ("settling", "unknown") or (d.status == "awaiting_code" and by_belo)
        if not needs:
            return
        wait = poll_wait_s(now - parse_iso(self.store.start(move["id"])["started_at"]))
        if wait is None:
            return
        async with self._lock(move["id"]):
            events = self.store.events(move["id"])
            if window_over and not any(e["kind"] == "code_window_closed" for e in events):
                self.store.add_event(move["id"], "code_window_closed", now=now, provider_ref=d.operation_ref)
            last = next((e for e in reversed(events) if e["kind"] == "status_poll"), None)
            if last is not None and (now - parse_iso(last["created_at"])).total_seconds() < wait:
                return
            try:
                res = await self.writer.get_status(operation_ref=d.operation_ref)
            except Exception as exc:  # noqa: BLE001 — una lectura fallida no cambia el estado: sigue ambiguo
                self.store.add_event(move["id"], "status_poll", now=now, provider_ref=d.operation_ref,
                                     error_code=type(exc).__name__[:60], detail={})
                return
            known = res.provider_status != "unknown"
            self.store.add_event(move["id"], "status_poll", now=now, provider_ref=d.operation_ref,
                                 provider_status=res.provider_status if known else None, error_code=res.error_code,
                                 detail={"raw": res.raw_sanitized})
        if res.provider_status == "success":
            await self._reconcile(move, self._clock())

    async def _reconcile(self, move, now: datetime) -> None:
        """Tras `success`: la alcancía debe haber subido al menos el monto movido. Si no, pausa del espacio."""
        move_id = move["id"]
        async with self._lock(move_id):
            events = self.store.events(move_id)
            if any(e["kind"] == "reconciliation" for e in events):
                return
            last = next((e for e in reversed(events) if e["kind"] == "status_poll"), None)
            if last is not None and last["detail_json"] == '{"reconcile": true}' and \
                    (now - parse_iso(last["created_at"])).total_seconds() < 10:
                return
            pin = self.store.pin(move["pinned_vault_id"])
            verdict = self.store.latest_verdict(move_id, "pre_initiate")
            before = json.loads(verdict["state_json"]).get("vault_balance_before_minor") if verdict else None
            try:
                vaults = await self.writer.list_vaults()
            except Exception:  # noqa: BLE001
                vaults = None
            vault = next((v for v in vaults or [] if v.vault_ref == pin["vault_ref"]), None)
            after = vault.balance_minor if vault else None
            if before is None or after is None:
                return                                          # no verificable ahora: sigue `succeeded`, se reintenta
            ok = after >= before + move["amount_minor"]
            with self.store.tx():
                self.store.add_event(move_id, "reconciliation", now=now, provider_ref=None,
                                     detail={"ok": ok, "before_minor": before, "after_minor": after,
                                             "expected_minor": before + move["amount_minor"]})
                if not ok and not self.store.is_paused(move["space_id"]):
                    self.store.add_pause(move["space_id"], True, "reconciliation_mismatch", now)
