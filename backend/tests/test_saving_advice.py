"""Dónde poner el ahorro: la regla pura (meta > mayor tasa en dólares > crear una), el desempate y la estimación."""

from __future__ import annotations

from decimal import Decimal

import pytest

from apoyo.domain import Vault, advise, connect_advice, parse_rate_pct
from apoyo.domain.saving_advice import monthly_estimate_minor

D = Decimal


def v(name, currency, rate=None, balance=None):
    return Vault(name, currency, None if rate is None else D(rate), None if balance is None else D(balance))


@pytest.mark.parametrize("raw,expected", [
    ("3.33%", D("3.33")), ("3,33 %", D("3.33")), (" 2.32 % ", D("2.32")), ("3", D("3")), (3.5, D("3.5")), ("0%", D("0")),
    (None, None), ("", None), ("abc", None), ("-1%", None), ("NaN", None), ("Infinity%", None), ("5000%", None),
    (True, None),
])
def test_parse_rate_pct(raw, expected):
    assert parse_rate_pct(raw) == expected


def test_estimacion_mensual_monto_por_tasa_sobre_12():
    # 63,70 × 3,33 % / 12 = 0,17677… -> 18 centavos
    assert monthly_estimate_minor(6_370, D("3.33")) == 18
    assert monthly_estimate_minor(6_370, D("0")) == 0
    assert monthly_estimate_minor(120_000, D("12")) == 1_200            # USD 1.200 al 12 % anual: USD 12 al mes


def test_la_meta_gana_aunque_otra_alcancia_rinda_mas():
    vaults = [v("Fondo flexible", "USDT", "3.33"), v("Viaje a Rosario", "USDC", "2.32")]
    got = advise(vaults, 6_370, "Viaje a Rosario")
    assert got.kind == "goal" and got.vault.name == "Viaje a Rosario"
    assert got.monthly_estimate_minor == 12                              # 63,70 × 2,32 % / 12 = 0,1231


def test_la_meta_se_reconoce_sin_acentos_ni_mayusculas():
    assert advise([v("  viaje  A ROSARIO ", "USD", "1")], 100, "Viaje a Rosario").kind == "goal"
    assert advise([v("Rosário", "USD", "1")], 100, "Rosario").kind == "goal"


def test_la_meta_en_otra_moneda_no_comparte_moneda_y_se_pasa_a_la_mayor_tasa():
    vaults = [v("Viaje a Rosario", "ARS", "40"), v("Inversion", "USDT", "3.33"), v("Otra", "USDC", "2")]
    got = advise(vaults, 6_370, "Viaje a Rosario")
    assert got.kind == "best_rate" and got.vault.name == "Inversion" and got.compared == 2


def test_meta_sin_tasa_legible_se_propone_pero_no_se_estima():
    got = advise([v("Viaje a Rosario", "USDC", None), v("Inversion", "USDT", "3.33")], 6_370, "Viaje a Rosario")
    assert got.kind == "goal" and got.monthly_estimate_minor is None


def test_sin_meta_gana_la_mayor_tasa_en_dolares_ignorando_otras_monedas():
    vaults = [v("Pesos", "ARS", "45"), v("Dólar", "USD", "1.5"), v("Inversion", "USDT", "3.33"), v("Cripto", "USDC", "3.3")]
    got = advise(vaults, 6_370, "Viaje a Rosario")
    assert got.kind == "best_rate" and got.vault.name == "Inversion" and got.monthly_estimate_minor == 18


def test_empate_de_tasa_gana_el_mayor_saldo_y_luego_el_nombre():
    tie = [v("B", "USDT", "3", "10"), v("A", "USDT", "3", "50"), v("C", "USDT", "3", "50")]
    assert advise(tie, 100).vault.name == "A"                            # saldo 50 empata con C: manda el nombre
    sin_saldo = [v("Zeta", "USDT", "3"), v("alfa", "USDT", "3")]
    assert advise(sin_saldo, 100).vault.name == "alfa"
    assert advise(list(reversed(sin_saldo)), 100).vault.name == "alfa"   # no depende del orden de entrada


def test_la_tasa_cero_es_una_tasa_legible():
    got = advise([v("Quieta", "USD", "0"), v("Sin dato", "USDT", None)], 6_370)
    assert got.vault.name == "Quieta" and got.monthly_estimate_minor == 0


def test_alcancias_en_dolares_sin_ninguna_tasa_legible_no_se_inventa_nada():
    assert advise([v("Una", "USDT", None), v("Otra", "USDC", None)], 6_370, "Viaje a Rosario") is None


def test_sin_alcancias_en_dolares_se_propone_crear_una():
    for vaults in ([], [v("Pesos", "ARS", "40")], [v("Sin moneda", None, "9")]):
        got = advise(vaults, 6_370, "Viaje a Rosario")
        assert got.kind == "create" and got.vault is None and got.monthly_estimate_minor is None
        assert got.amount_minor == 6_370


@pytest.mark.parametrize("amount", [0, -5, True, 63.7])
def test_sin_monto_valido_no_hay_propuesta(amount):
    assert advise([v("Inversion", "USDT", "3.33")], amount) is None


def test_la_estimacion_nunca_pasa_por_float():
    # 0,1 USD a 3 % da 0,00025 al mes: con float binario los redondeos de este tipo se desvían; con Decimal es exacto
    assert monthly_estimate_minor(10, D("3")) == 0
    assert monthly_estimate_minor(10_000_000, D("3.3333")) == 27_778


def test_si_gana_la_meta_y_otra_rinde_mas_se_anota_como_dato_sin_cambiar_la_propuesta():
    vaults = [v("Fondo flexible", "USDT", "3.33", "10"), v("Otro", "USD", "3.33", "50"), v("Viaje a Rosario", "USDC", "2.32"),
              v("Pesos", "ARS", "40")]
    got = advise(vaults, 6_370, "Viaje a Rosario")
    assert got.kind == "goal" and got.vault.name == "Viaje a Rosario" and got.better.name == "Otro"   # mayor tasa, luego saldo


@pytest.mark.parametrize("vaults", [
    [v("Viaje a Rosario", "USDC", "3.33"), v("Otra", "USDT", "2")],            # la meta ya es la que más rinde
    [v("Viaje a Rosario", "USDC", "3"), v("Otra", "USDT", "3")],               # empate: no rinde «más»
    [v("Viaje a Rosario", "USDC", None), v("Otra", "USDT", "9")],              # sin tasa de la meta no se compara
    [v("Viaje a Rosario", "USDC", "2"), v("Otra", "USDT", None)],              # la otra sin tasa legible
    [v("Viaje a Rosario", "USDC", "2"), v("Pesos", "ARS", "40")],              # otra moneda no es comparable
])
def test_no_hay_mejor_si_ninguna_otra_en_dolares_rinde_mas(vaults):
    assert advise(vaults, 6_370, "Viaje a Rosario").better is None


def test_sin_belo_conectado_solo_se_invita_a_conectar():
    got = connect_advice(6_370)
    assert got.kind == "connect" and got.vault is None and got.monthly_estimate_minor is None
    assert connect_advice(0) is None and connect_advice(-1) is None
