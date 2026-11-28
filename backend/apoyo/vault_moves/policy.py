"""Política pura de movimientos reales: `evaluate_vault_move(move, state, limits, now, stage) -> Verdict`.

Sin E/S. Evalúa TODAS las reglas y devuelve el peor resultado con sus códigos (mismo estilo que `apoyo.policy`).
El estado lo arma el servicio desde el registro y desde lecturas frescas de belo; esta función nunca confía en un
campo que venga del cliente.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

SUPPORTED_CURRENCIES = ("USDT", "USDC")
ALLOWED_WRITE_SCOPES = frozenset({"vaults:read", "vaults:write", "account:read", "transactions:read"})
REQUIRED_WRITE_SCOPE = "vaults:write"
Stage = Literal["proposal", "pre_initiate"]
# Una fuente válida es un ahorro del corte: `executed` (cuenta simulada) o `proposed` (corte sobre datos reales de
# belo, que solo propone y nunca ejecuta). Una propuesta vencida (`expired`), descartada o sin evaluar no sirve.
SOURCE_STATUSES = frozenset({"executed", "proposed"})


def scope_allowed(scope: str | None) -> bool:
    """El vínculo de escritura solo puede traer permisos de alcancías (y lecturas): ni transferencias ni swaps."""
    granted = set((scope or "").split())
    return REQUIRED_WRITE_SCOPE in granted and granted <= ALLOWED_WRITE_SCOPES


@dataclass(frozen=True)
class Limits:
    first_time_count: int
    first_time_cap_minor: int
    per_move_cap_minor: int
    daily_cap_minor: int
    monthly_cap_minor: int


@dataclass(frozen=True)
class MoveFacts:
    """Lo que se evalúa: la propuesta (inmutable) tal como quedó en el registro."""

    space_id: str
    source_intent_id: str
    source_amount_minor: int
    amount_minor: int
    currency: str
    pinned_vault_id: str | None
    proposal_sha256: str


@dataclass(frozen=True)
class SourceFacts:
    space_id: str
    kind: str
    status: str
    created_at: datetime
    amount_minor: int


@dataclass(frozen=True)
class PolicyState:
    enabled: bool
    enabled_space_id: str
    kill_switch: bool
    space_paused: bool
    moves_paused: bool
    link_present: bool
    link_scope: str | None
    link_expired: bool
    genesis_at: datetime | None
    source: SourceFacts | None
    source_moved_by_other: bool
    pinned_vault_id: str | None          # la alcancía fijada AHORA
    pinned_currency: str | None
    vault_found_now: bool                # la alcancía fijada aparece en una lectura fresca de belo
    vault_currency_now: str | None
    approved_sha256: str | None          # solo en `pre_initiate`: el hash que la persona firmó
    in_flight_other: bool
    balance_minor: int | None            # saldo real en la moneda de la alcancía; None = ilegible
    reconciled_count: int
    spent_24h_minor: int
    spent_month_minor: int


@dataclass(frozen=True)
class Verdict:
    outcome: Literal["allowed", "blocked"]
    primary_code: str
    codes: tuple[str, ...] = field(default_factory=tuple)
    state: dict = field(default_factory=dict)


def _first_time(state: PolicyState, limits: Limits) -> bool:
    return state.reconciled_count < limits.first_time_count


def evaluate_vault_move(move: MoveFacts, state: PolicyState, limits: Limits, now: datetime, stage: Stage) -> Verdict:
    codes: list[str] = []

    def add(code: str) -> None:
        if code not in codes:
            codes.append(code)

    if not state.enabled or move.space_id != state.enabled_space_id:
        add("VAULT_MOVES_DISABLED")
    if state.kill_switch:
        add("GLOBAL_KILL_SWITCH")
    if state.space_paused:
        add("PAUSED")
    if state.moves_paused:
        add("VAULT_MOVES_PAUSED")

    if not state.link_present or state.link_expired:
        add("WRITE_LINK_MISSING")
    elif not scope_allowed(state.link_scope):
        add("WRITE_SCOPE_NOT_ALLOWED")

    src = state.source
    if src is None or src.space_id != move.space_id or src.kind != "savings_conversion" or src.status not in SOURCE_STATUSES:
        add("SOURCE_NOT_EXECUTED_SAVINGS")
    elif state.genesis_at is None or src.created_at <= state.genesis_at:
        add("SOURCE_BEFORE_WRITE_LINK")
    if state.source_moved_by_other:
        add("SOURCE_ALREADY_MOVED")

    if state.pinned_vault_id is None:
        add("VAULT_NOT_PINNED")
    elif not state.vault_found_now:
        add("VAULT_NOT_FOUND_NOW")
    if state.pinned_vault_id is not None and (
            move.currency not in SUPPORTED_CURRENCIES
            or (state.pinned_currency is not None and state.pinned_currency not in SUPPORTED_CURRENCIES)
            or (state.vault_found_now and (state.vault_currency_now != move.currency
                                           or state.vault_currency_now not in SUPPORTED_CURRENCIES))):
        add("VAULT_CURRENCY_NOT_SUPPORTED")

    if stage == "pre_initiate" and (state.approved_sha256 != move.proposal_sha256
                                    or (state.pinned_vault_id is not None and state.pinned_vault_id != move.pinned_vault_id)):
        add("PROPOSAL_CHANGED")

    if move.amount_minor <= 0 or move.amount_minor > move.source_amount_minor:
        add("INVALID_AMOUNT")

    first_time = _first_time(state, limits)
    if first_time:
        if move.amount_minor > limits.first_time_cap_minor:
            add("OVER_FIRST_TIME_CAP")
    elif move.amount_minor > limits.per_move_cap_minor:
        add("OVER_PER_MOVE_CAP")
    if state.spent_24h_minor + move.amount_minor > limits.daily_cap_minor:
        add("OVER_DAILY_CAP")
    if state.spent_month_minor + move.amount_minor > limits.monthly_cap_minor:
        add("OVER_MONTHLY_CAP")

    if state.in_flight_other:
        add("MOVE_IN_FLIGHT")

    if state.balance_minor is None:
        add("BALANCE_UNKNOWN")
    elif state.balance_minor < move.amount_minor:
        add("INSUFFICIENT_BALANCE")

    used = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(state).items() if k != "source"}
    if state.source is not None:
        used["source"] = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(state.source).items()}
    used.update(evaluated_at=now.isoformat(), stage=stage, first_time=first_time, amount_minor=move.amount_minor,
                limits=asdict(limits))
    if codes:
        return Verdict("blocked", codes[0], tuple(codes), used)
    return Verdict("allowed", "OK", (), used)
