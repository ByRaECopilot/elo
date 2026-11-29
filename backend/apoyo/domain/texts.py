"""Textos de regla (es), compartidos por la política (códigos) y explain (frases)."""

from apoyo.domain import types as t

# Texto de regla (es). {cap}, {cap_pct}, {threshold} los resuelve explain.
RULE_TEXT: dict[str, str] = {
    t.KILL: "El operador detuvo todos los movimientos.",
    t.PAUSED: "Tu agente está en pausa.",
    t.INVALID_AMOUNT: "El monto no es válido.",
    t.UNREGISTERED_DESTINATION: "Solo pago a destinos que tú registraste.",
    t.DESTINATION_REPLACED: "Cambiaste esa cuenta después de preparar el envío; no envío a la anterior.",
    t.DESTINATION_NOT_VERIFIED: "Esa cuenta todavía no confirmó la palabra secreta: no envío nada ahí.",
    t.DESTINATION_HELD: "Retuve esa cuenta: hubo 3 intentos fallidos de la palabra secreta.",
    t.OBLIGATION_ALREADY_COVERED: "Ese pago ya está cubierto para ese mes.",
    t.OVER_PER_MOVE_CAP: "Supera tu tope por movimiento ({cap}).",
    t.OVER_MONTHLY_SUPPORT_CAP: "Superaría tu tope de apoyo del mes ({cap_pct} de lo que cobraste).",
    t.BALANCE_UNKNOWN: "No pude confirmar tu saldo; no muevo nada a ciegas.",
    t.INSUFFICIENT_BALANCE: "No alcanza el saldo.",
    t.INSUFFICIENT_AFTER_OBLIGATIONS: "Si lo envío, no alcanzan tus pagos propios del mes.",
    t.FX_QUOTE_UNAVAILABLE: "No tengo una cotización confiable; no cambio a ciegas.",
    t.NEEDS_APPROVAL_ABOVE_THRESHOLD: "Supera tu umbral de {threshold}: necesita tu OK.",
    t.NEEDS_APPROVAL_ORDER: "Lo pediste tú y todo pedido espera tu OK.",
    t.WITHIN_MANDATE: "Está dentro del plan que firmaste.",
}

# Con el tope mensual en 0 (nada cobrado y repartido todavía en el mes) la frase de la regla dice cuál es el problema.
SUPPORT_CAP_ZERO_TEXT = "Tu tope de apoyo del mes es 0: necesitas un cobro primero."
