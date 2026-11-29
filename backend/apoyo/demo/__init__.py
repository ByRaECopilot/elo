"""Persona de demo: Lucía Ferreyra (spec.md §2, functional.md §9). Valores de ejemplo, simulados."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from apoyo.belo import DemoControls
from apoyo.domain import BagRule, MandateRules, Vault
from apoyo.ledger import Ledger

PERSONAS = {
    "demo_default": {
        "display_name": "Lucía Ferreyra", "city": "Lima", "home_country": "Argentina",
        "timezone": "America/Lima",
    },
    # Cuenta propia (F-17): el nombre sale de la cuenta, no de la persona de ejemplo.
    "owner": {"display_name": "tú", "city": "", "home_country": "", "timezone": "America/Lima"},
}
OWNER_TIMEZONE = PERSONAS["owner"]["timezone"]


# Compras que «Simular compra con la tarjeta» va mostrando, en orden: (comercio, monto en centavos de sol). La tercera
# no se reconoce por su nombre a propósito: es la que Elo pregunta.
DEMO_CARD_PURCHASES: tuple[tuple[str, int], ...] = (("Taxi", 2_500), ("Supermercado", 14_000), ("Inversiones Delta S.A.C.", 6_000))
DEMO_CARD_CURRENCY = "PEN"
# Lo que Lucía le debe a Arjun por el proyecto con la agencia de EE. UU. (USD 250,00; supera el umbral de OK de USD 100).
TEAM_DEMO_AMOUNT_MINOR = 25_000


# Alcancías simuladas de Lucía (solo se muestran para la recomendación de dónde ahorrar; no mueven nada). La de la meta
# rinde menos que la flexible a propósito: la recomendación explica por qué gana la de la meta.
DEMO_VAULTS: tuple[Vault, ...] = (
    Vault("Viaje a Rosario", "USDC", Decimal("2.32"), Decimal("540")),
    Vault("Fondo flexible", "USDT", Decimal("3.33"), Decimal("120")),
)


def persona_info(persona_key: str, owner_name: str | None = None) -> dict[str, str]:
    p = PERSONAS[persona_key]
    return {"display_name": owner_name or p["display_name"], "city": p["city"], "home_country": p["home_country"]}


async def seed_owner_space(ledger: Ledger, controls: DemoControls, space_id: str, now: datetime) -> None:
    """Espacio propio vacío: sin Lucía, sin beneficiarios ni mandato (la persona arma su plan en el onboarding).
    Solo lo que el sistema siempre necesita: su meta propia y las cuentas en cero del simulador."""
    ledger.add_destination(space_id=space_id, now=now, kind="own_goal", address="goal:mi-meta", label="Mi meta",
                           provenance="system", beneficiary_id=None)
    await controls.seed_space(space_id, "owner")


async def seed_persona(ledger: Ledger, controls: DemoControls, space_id: str, now: datetime) -> None:
    """Beneficiarios, destinos propios y mandato `preset` firmado. El saldo (main 0, meta USDT 540) va al simulador."""
    add = lambda **kw: ledger.add_destination(space_id=space_id, now=now, **kw)  # noqa: E731
    graciela = ledger.add_beneficiary(space_id, "Graciela", "mamá", now)
    tomas = ledger.add_beneficiary(space_id, "Tomás", "hermano", now)
    arjun = ledger.add_beneficiary(space_id, "Arjun", "colaborador", now)
    rent = add(kind="biller", address="biller:alquiler-lima", label="Alquiler · Lima", provenance="user_registered",
               beneficiary_id=None)
    phone = add(kind="biller", address="biller:celular-internet", label="Celular e internet",
                provenance="user_registered", beneficiary_id=None)
    d_graciela = add(kind="bank_account", address="0170000000000012345678", label="Graciela · Rosario",
                     provenance="user_registered", beneficiary_id=graciela)
    d_tomas = add(kind="bank_account", address="0170000000000087654321", label="Tomás · Rosario",
                  provenance="user_registered", beneficiary_id=tomas)
    d_arjun = add(kind="belo_tag", address="arjun.designs", label="Arjun · belo", provenance="user_registered",
                  beneficiary_id=arjun)
    # las cuentas de los familiares y del colaborador nacen confirmadas (motivo `seed`, sin palabra): la demo arranca
    # lista para cortar
    for family_destination in (d_graciela, d_tomas, d_arjun):
        ledger.add_destination_status(space_id=space_id, destination_id=family_destination, status="verified",
                                      reason="seed", secret_id=None, now=now)
    add(kind="own_goal", address="goal:viaje-a-rosario", label="Viaje a Rosario", provenance="system",
        beneficiary_id=None)
    rules = MandateRules.model_validate({
        "base_currency": "USD",
        "expected_monthly_income_minor": 200_000,
        "priority_order": ["obligations", "team", "support", "buffer", "savings"],
        "obligations": [
            {"key": "rent", "label": "Alquiler", "destination_id": rent, "pay_amount_minor": 180_000,
             "pay_currency": "PEN", "due_day": 5},
            {"key": "phone_internet", "label": "Celular + internet", "destination_id": phone,
             "pay_amount_minor": 15_000, "pay_currency": "PEN", "due_day": 10},
        ],
        "support": [
            {"beneficiary_id": graciela, "destination_id": d_graciela, "purpose": "luz y gas",
             "pay_amount_minor": 9_000_000, "pay_currency": "ARS"},
            {"beneficiary_id": tomas, "destination_id": d_tomas, "purpose": "cuota de la facultad",
             "pay_amount_minor": 20_000_000, "pay_currency": "ARS"},
        ],
        # «Arjun · diseñador en India»: se le debe por el proyecto con la agencia; el pago sale solo cuando ese cobro entra
        "team": [
            {"beneficiary_id": arjun, "destination_id": d_arjun, "project": "Proyecto con agencia",
             "pay_amount_minor": TEAM_DEMO_AMOUNT_MINOR, "pay_currency": "USD"},
        ],
        "support_cap_income_bps": 1500,
        "buffer_target_minor": 30_000,
        "savings": {"goal_name": "Viaje a Rosario", "goal_target_minor": 120_000, "surplus_bps": 3000,
                    "target_asset": "USDT"},
        "approval_threshold_minor": 10_000,
        "per_move_cap_minor": 25_000,
        "cut_schedule": {"rules": [{"kind": "monthly_day", "day": 15, "time": "18:00"},
                                   {"kind": "month_end", "time": "18:00"}]},
        "approval_window_minutes": 15,
    })
    ledger.add_mandate(space_id=space_id, rules=rules, source="preset", session_id=None, now=now)
    await controls.seed_space(space_id, "demo_default")


# La bolsa de ejemplo que firma «Simular noche de Elo» cuando la demo todavía no tiene una: USD 100, perfil moderado,
# sobre las alcancías de arriba. Sin ese botón el plan de Lucía no trae bolsa y todas sus cifras quedan como están.
DEMO_BAG = BagRule(amount_minor=10_000, profile="moderate")
