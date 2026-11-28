"""Textos del aviso de faltante (web y Telegram): español neutro con tuteo, «belo» en minúscula.

Todo es texto y propuesta: ninguna de estas opciones mueve dinero ni se ejecuta sin que la persona lo decida."""

from __future__ import annotations

from datetime import date

from apoyo.domain import Money, Shortfall
from apoyo.domain.timeutil import MONTH_NAMES_ES

PROPOSAL_NOTE = "Es una propuesta: Elo no mueve nada de tu cuenta de belo."
NO_OK_NO_MOVE = "Nada se mueve sin tu OK."


def _usd(amount) -> str:
    """`Decimal` en USD -> «USD 480,00» (centavos exactos, sin pasar por float)."""
    return Money(int(amount * 100), "USD").display


def when(day: date, today: date) -> str:
    """«el 5» dentro del mes en curso; «el 5 de diciembre» si cae en otro."""
    if (day.year, day.month) == (today.year, today.month):
        return f"el {day.day}"
    return f"el {day.day} de {MONTH_NAMES_ES[day.month - 1]}"


def _own(label: str) -> str:
    """«Alquiler» -> «tu alquiler»; un nombre propio o sigla («Netflix», «ABL») se respeta."""
    plain = label.strip()
    head = plain if plain[1:2].isupper() else plain[:1].lower() + plain[1:]
    return f"tu {head}"


def headline(s: Shortfall) -> str:
    return f"Ojo: te faltarían {_usd(s.amount)} para {_own(s.payment.label)} del día {s.payment.due_on.day}"


def detail(s: Shortfall, today: date, proposal: bool) -> str:
    own = _own(s.payment.label)
    text = (f"{own[:1].upper() + own[1:]} vence {when(s.payment.due_on, today)} y tu cobro esperado llega "
            f"{when(s.collection.expected_on, today)}: te faltarían {_usd(s.amount)}.")
    return f"{text} {PROPOSAL_NOTE}" if proposal else text


def options(s: Shortfall, today: date, reserve: object) -> list[dict]:
    """Las salidas que Elo propone, solo texto. `use_reserve` aparece únicamente si la reserva alcanza."""
    own = _own(s.payment.label)
    due, got = when(s.payment.due_on, today), when(s.collection.expected_on, today)
    out: list[dict] = []
    if s.reserve_covers:
        out.append({
            "key": "use_reserve", "title": "Usar tu reserva para cubrirlo",
            "detail": (f"Tu reserva tiene {_usd(reserve)} y alcanza. Elo propondría pagar {own} con ella y la "
                       f"repondría con tu próximo cobro, según tu plan. {NO_OK_NO_MOVE}"),
            "draft": None})
    out.append({
        "key": "ask_client_advance", "title": "Pedirle al cliente que adelante el pago",
        "detail": (f"Si el cobro llega antes de {due}, {own} queda cubierto. Te dejo el mensaje listo; "
                   "Elo no lo envía por ti."),
        "draft": (f"Hola, ¿cómo estás? ¿Podrías adelantar el pago pendiente para que me llegue antes de {due}? "
                  "Tengo un pago con esa fecha. ¡Gracias!")})
    out.append({
        "key": "move_cut", "title": "Mover la fecha del corte",
        "detail": (f"Si tu corte cae {got}, cuando ya entró el cobro, Elo reparte con ese dinero y paga {own}, aunque "
                   f"unos días después de su fecha. La fecha se cambia en tu plan, con tu firma. {NO_OK_NO_MOVE}"),
        "draft": None})
    return out


def telegram_text(s: Shortfall, today: date, proposal: bool, reserve: object) -> str:
    lines = [detail(s, today, proposal), "", "Opciones (nada se mueve sin tu OK):"]
    lines += [f"• {o['title']}" for o in options(s, today, reserve)]
    lines += ["", "Abre Elo para decidir."]
    return "\n".join(lines)
