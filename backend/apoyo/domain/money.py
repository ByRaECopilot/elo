"""Dinero: enteros en unidad mínima, cotizaciones en Decimal. Nunca float."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

EXPONENTS: dict[str, int] = {"USD": 2, "PEN": 2, "ARS": 2, "USDT": 6, "USDC": 6}
_PREFIX = {"PEN": "S/ ", "USDT": "USD ", "USDC": "USD "}  # la persona no ve cripto: el token solo va en `rail`


def exponent(currency: str) -> int:
    return EXPONENTS[currency]


def format_amount(amount_minor: int, currency: str) -> str:
    """es-AR con símbolo: «S/ 1.800,00», «ARS 90.000,00», «USD 304,28» (2 decimales, hacia abajo); negativo «-USD 12,00»."""
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise TypeError("amount_minor debe ser int")
    exp = EXPONENTS[currency]
    sign = "-" if amount_minor < 0 else ""
    cents = abs(amount_minor) // (10 ** (exp - 2)) if exp > 2 else abs(amount_minor)
    whole, frac = divmod(cents, 100)
    whole_s = f"{whole:,}".replace(",", ".")
    prefix = _PREFIX.get(currency, f"{currency} ")
    return f"{sign}{prefix}{whole_s},{frac:02d}"


@dataclass(frozen=True)
class Money:
    amount_minor: int
    currency: str

    def __post_init__(self) -> None:
        if isinstance(self.amount_minor, bool) or not isinstance(self.amount_minor, int):
            raise TypeError("Money.amount_minor debe ser int (nunca float)")
        if self.currency not in EXPONENTS:
            raise ValueError(f"moneda desconocida: {self.currency}")

    @property
    def display(self) -> str:
        return format_amount(self.amount_minor, self.currency)

    def to_dict(self) -> dict:
        return {"amount_minor": self.amount_minor, "currency": self.currency, "display": self.display}


def usd(amount_minor: int) -> Money:
    return Money(amount_minor, "USD")


def _units(minor: int, currency: str) -> Decimal:
    return Decimal(minor) / (Decimal(10) ** EXPONENTS[currency])


def debit_for_pay(pay_minor: int, pay_currency: str, rate: Decimal) -> int:
    """USD (centavos) necesarios para pagar `pay_minor`; redondeo HACIA ARRIBA (se reserva de más)."""
    usd_value = _units(pay_minor, pay_currency) / rate
    return int((usd_value * 100).to_integral_value(rounding=ROUND_CEILING))


def pay_for_debit(debit_minor: int, pay_currency: str, rate: Decimal) -> int:
    """Monto en la moneda de la contraparte que compra `debit_minor` USD; HACIA ABAJO."""
    value = (Decimal(debit_minor) / 100) * rate * (Decimal(10) ** EXPONENTS[pay_currency])
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def floor_bps(amount_minor: int, bps: int) -> int:
    """Monto derivado de un %: hacia abajo (un tope nunca se excede)."""
    return (amount_minor * bps) // 10000
