"""Frases fijas del bot y el resumen en lenguaje simple de un borrador."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from apoyo.domain import Money
from apoyo.domain.expenses import CATEGORIES, CATEGORY_LABELS
from apoyo.explain import pct_text

START_NEEDS_INVITE = "Este bot solo funciona con un link de invitación."
BENEFICIARY_ONLY = "Este chat solo sirve para confirmar cuentas."
LINK_USED = "Ese link ya se usó o venció. Pide uno nuevo."
CROSS_FOR_RELATIVE = "Este link es para tu familiar, no para ti."
CROSS_ALREADY_RELATIVE = "Este chat ya está vinculado como familiar en este plan."
OWNER_LINKED = "Listo, conecté este chat con tu plan."
NOT_ALLOWED = "No puedo hacer eso desde este chat."
ONLY_THE_WORD = "Escribe solo la palabra secreta que acordaron por llamada."
VERIFY_UNAVAILABLE = "No pude revisar eso ahora. Intenta de nuevo en un rato."
ROUND_CLOSED = "Esa cuenta ya no está esperando confirmación."
NO_PLAN = "Todavía no hay un plan firmado."
NOT_AVAILABLE = "Todavía no tengo ese dato."
DRAFT_FAILED = "No pude leer tu texto. Pruébalo de nuevo o llénalo a mano en tu panel."
DRAFT_RATE = "Llegaste al tope de mensajes por hora. Vuelve a intentarlo más tarde."
NOT_UNDERSTOOD = "No te entendí. Escribe /ayuda para ver lo que puedo hacer."
ONLY_BELO_EXPENSES = ("Solo registro lo que pagas con belo: no anoto gastos a mano. Cuando pagues con tu tarjeta, te "
                      "aviso aquí y lo categorizo solo.")
NOTE_NEEDS_SINGLE = "Ese aviso junta varias compras: déjale el detalle desde tu panel."
CHANGE_CATEGORY_LABEL = "Cambiar categoría"
DRAFT_READY = "Te dejé el borrador en tu panel para que lo revises y lo firmes."
HELP = (
    "Puedo avisarte de cada corte y pedirte el OK con botones.\n"
    "/plan: tu plan vigente\n"
    "/corte: el próximo corte y lo cobrado\n"
    "/mes: tu mes, en simple\n"
    "/ayuda: esta lista\n"
    "Lo que pagues con belo lo veo solo: lo categorizo, lo resto de tu libre en Tu mes y te aviso aquí. Para dejarle "
    "un detalle a un pago, respóndeme su aviso.\n"
    "Para cambiar tu plan, escríbemelo con tus palabras: te dejo un borrador en el panel y lo firmas tú allá."
)
ACCEPTANCE_NEEDED = ("Esta transferencia mueve dinero real. Para enviar, responde al mensaje de la aprobación escribiendo "
                     "exactamente:\n{phrase}")
ACCEPTANCE_MISMATCH = ("No coincide con lo que debes escribir, así que no moví nada. Responde al mensaje de la aprobación "
                       "escribiendo exactamente:\n{phrase}")
ACCEPTANCE_NOT_REPLY = "Para aceptar, responde directamente al mensaje de la aprobación (no lo escribas suelto)."
APPROVE_LABEL = "Aprobar"
REJECT_LABEL = "No enviar"
MAX_SECRET_LEN = 64


def looks_like_acceptance(text: str) -> bool:
    """¿Parece la aceptación escrita de una transferencia («Acepto transferir…»)? Suelta, sin responder a la aprobación, no vale."""
    return " ".join(text.split()).casefold().startswith("acepto transferir")


def could_be_secret_word(text: str) -> bool:
    """Una palabra secreta válida mide 4..64 caracteres normalizados; lo más largo no puede serlo. Normaliza igual
    que la verificación (NFKD, sin marcas, casefold, espacios colapsados) solo para medir."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return len(" ".join(stripped.casefold().split())) <= MAX_SECRET_LEN


def category_buttons(movement_id: str) -> list[tuple[str, str]]:
    return [(CATEGORY_LABELS[c], f"ec:{movement_id}:{c}") for c in CATEGORIES]


def _merchant(row) -> str:
    return row["counterparty"] or row["description"] or "un comercio"


def _expense_amounts(row) -> str:
    own = Money(int(row["amount_minor"]), row["currency"]).display
    return own if row["currency"] == "USD" else f"{own} ({Money(int(row['usd_minor']), 'USD').display})"


def expense_notice(row) -> str:
    """Un pago hecho con belo, ya categorizado."""
    return (f"Pagaste {_expense_amounts(row)} en {_merchant(row)}: lo dejé en {CATEGORY_LABELS[row['category']]}. "
            "Si quieres, respóndeme este mensaje con un detalle.")


def expense_batch(rows) -> str:
    lines = [f"• {Money(int(r['amount_minor']), r['currency']).display} en {_merchant(r)} → "
             f"{CATEGORY_LABELS[r['category']]}" for r in rows]
    return ("Pagaste con belo:\n" + "\n".join(lines) +
            "\nSi alguna no va en esa categoría, cámbiala en tu panel.")


def expense_question(row) -> str:
    return (f"Pagaste {_expense_amounts(row)} en {_merchant(row)} y no sé en qué categoría dejarlo. "
            "¿En cuál va?")


def expense_changed(row) -> str:
    note = f" Detalle: {row['note']}." if row["note"] else ""
    return (f"Listo: {Money(int(row['amount_minor']), row['currency']).display} en {_merchant(row)} quedó en "
            f"{CATEGORY_LABELS[row['category']]}.{note} Respóndeme este mensaje si quieres dejarle un detalle.")


def expense_detail_saved(row) -> str:
    return (f"Listo, dejé el detalle «{row['note']}» en tu pago de "
            f"{Money(int(row['amount_minor']), row['currency']).display} en {_merchant(row)}.")


def expense_found(row) -> str:
    return (f"Ese pago ya está registrado: {Money(int(row['amount_minor']), row['currency']).display} en "
            f"{_merchant(row)}, en {CATEGORY_LABELS[row['category']]}. Para dejarle un detalle, respóndeme su aviso.")


def verified_for_relative(label: str) -> str:
    return f"Listo, confirmé la cuenta {label}. Gracias."


def mismatch(left: int) -> str:
    if left <= 0:
        return "No coincide."
    return f"No coincide. Te quedan {left} intento{'s' if left != 1 else ''}."


def held_for_relative(owner: str) -> str:
    return f"Esa cuenta quedó retenida por demasiados intentos. {owner} se va a comunicar contigo."


# Lo que Telegram vuelve enlace o contacto: URL, dominios, @usuarios y números de teléfono.
_LINKISH = re.compile(r"(?:https?://|www\.)\S+|@\w+|\+?\d[\d\s().-]{4,}\d|\b[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?:/\S*)?",
                      re.IGNORECASE)
_PLAIN_MAX = 40


def plain_text(text: str, fallback: str, limit: int = _PLAIN_MAX) -> str:
    """Texto libre de una persona que el bot oficial repite a un tercero: sin enlaces, usuarios ni teléfonos, en una
    línea y acotado. Así una cuenta registrada con un texto engañoso no usa la voz del bot para hacer phishing."""
    clean = " ".join(_LINKISH.sub(" ", text).split())[:limit].strip(" .,:;·-")
    return clean or fallback


def verification_request(owner: str, name: str, label: str, masked: str, team: bool = False) -> str:
    what = "pagarte lo del proyecto" if team else "enviarte apoyo"
    owner, name = plain_text(owner, "Tu contacto"), plain_text(name, "quien recibe")
    label = plain_text(label, "una cuenta")
    return (f"Hola, {name}. {owner} registró una cuenta para {what}: {label} {masked}. "
            "Escribe la palabra secreta que acordaron por llamada.")


def _money(amount_minor: int, currency: str) -> str:
    return Money(int(amount_minor), currency).display


def _cut_rule(rule: dict[str, Any]) -> str:
    kind, time = rule.get("kind"), rule.get("time", "")
    if kind == "weekly":
        days = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
        return f"cada {days[(int(rule['weekday']) - 1) % 7]} a las {time}"
    if kind == "monthly_day":
        return f"el día {rule['day']} de cada mes a las {time}"
    return f"el último día del mes a las {time}"


def draft_summary(rules: dict[str, Any]) -> str:
    """El borrador en frases simples. Solo lee la salida ya validada del modelo."""
    lines: list[str] = []
    if "expected_monthly_income_minor" in rules:
        lines.append(f"Cobro esperado al mes: {_money(rules['expected_monthly_income_minor'], 'USD')}.")
    for o in rules.get("obligations", []):
        due = f" el día {o['due_day']}" if o.get("due_day") else ""
        amount = _money(o["pay_amount_minor"], o["pay_currency"]) if o.get("pay_amount_minor") else "falta el monto"
        lines.append(f"Pago {o['label']}: {amount}{due}.")
    for s in rules.get("support", []):
        amount = _money(s["pay_amount_minor"], s["pay_currency"]) if s.get("pay_amount_minor") else "falta el monto"
        purpose = f" ({s['purpose']})" if s.get("purpose") else ""
        lines.append(f"Apoyo a {s['beneficiary_name']}{purpose}: {amount}.")
    if "support_cap_income_bps" in rules:
        lines.append(f"Todo el apoyo no pasa de {pct_text(rules['support_cap_income_bps'])} de lo que cobres en el mes.")
    if "buffer_target_minor" in rules:
        lines.append(f"Reserva: {_money(rules['buffer_target_minor'], 'USD')}.")
    sv = rules.get("savings")
    if sv:
        goal = f" a «{sv['goal_name']}»" if sv.get("goal_name") else ""
        lines.append(f"Ahorro: {pct_text(sv['surplus_bps'])} del sobrante{goal}.")
    if "approval_threshold_minor" in rules:
        lines.append(f"Te pido el OK desde {_money(rules['approval_threshold_minor'], 'USD')}.")
    cuts = (rules.get("cut_schedule") or {}).get("rules", [])
    if cuts:
        lines.append("Cortes: " + "; ".join(_cut_rule(r) for r in cuts) + ".")
    if "approval_window_minutes" in rules:
        lines.append(f"Plazo para responder un OK: {rules['approval_window_minutes']} min.")
    return "\n".join(lines) if lines else "No encontré datos de un plan en tu texto."
