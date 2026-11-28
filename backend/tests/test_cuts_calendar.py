"""Calendario de cortes y pagos propios por vencimiento: funciones puras (functional.md §2.1 y §3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apoyo.cuts import latest_due_cut, next_cut_at, obligations_due_at
from apoyo.domain import CutSchedule, iso

from .helpers import lucia_rules

LIMA = "America/Lima"
LUCIA = CutSchedule.model_validate({"rules": [{"kind": "monthly_day", "day": 15, "time": "18:00"},
                                              {"kind": "month_end", "time": "18:00"}]})


def utc(*a) -> datetime:
    return datetime(*a, tzinfo=UTC)


def sched(*rules) -> CutSchedule:
    return CutSchedule.model_validate({"rules": list(rules)})


# ---------------------------------------------------------------- next_cut_at
def test_ejemplo_de_lucia_despues_del_28_nov():
    after = utc(2026, 11, 28, 15, 0)
    first = next_cut_at(LUCIA, LIMA, after)
    assert iso(first) == "2026-11-30T23:00:00.000Z"
    assert iso(next_cut_at(LUCIA, LIMA, first)) == "2026-12-15T23:00:00.000Z"     # estrictamente mayor
    assert iso(next_cut_at(LUCIA, LIMA, utc(2026, 12, 15, 23, 0, 1))) == "2026-12-31T23:00:00.000Z"


def test_semanal_despues_del_viernes_exacto_va_al_viernes_siguiente():
    weekly = sched({"kind": "weekly", "weekday": 5, "time": "18:00"})
    friday = utc(2026, 11, 27, 23, 0)                                  # vie 27-nov 18:00 Lima
    assert iso(next_cut_at(weekly, LIMA, friday)) == "2026-12-04T23:00:00.000Z"
    assert iso(next_cut_at(weekly, LIMA, friday - timedelta(seconds=1))) == "2026-11-27T23:00:00.000Z"


def test_fin_de_mes_con_febrero_y_anio_bisiesto():
    end = sched({"kind": "month_end", "time": "09:30"})
    assert iso(next_cut_at(end, LIMA, utc(2027, 2, 1))) == "2027-02-28T14:30:00.000Z"
    assert iso(next_cut_at(end, LIMA, utc(2028, 2, 1))) == "2028-02-29T14:30:00.000Z"
    assert iso(next_cut_at(end, LIMA, utc(2026, 12, 31, 14, 30))) == "2027-01-31T14:30:00.000Z"   # cambio de año


def test_dos_reglas_en_el_mismo_instante_dan_un_solo_corte():
    both = sched({"kind": "monthly_day", "day": 28, "time": "18:00"}, {"kind": "weekly", "weekday": 6, "time": "18:00"})
    # sáb 28-nov es día 28 y sábado: un único instante
    assert iso(next_cut_at(both, LIMA, utc(2026, 11, 28, 15, 0))) == "2026-11-28T23:00:00.000Z"
    assert iso(next_cut_at(both, LIMA, utc(2026, 11, 28, 23, 0))) == "2026-12-05T23:00:00.000Z"


def test_la_zona_del_espacio_rige_la_hora():
    daily = sched({"kind": "weekly", "weekday": 1, "time": "08:00"})
    assert iso(next_cut_at(daily, "Asia/Tokyo", utc(2026, 11, 28))) == "2026-11-29T23:00:00.000Z"   # lun 30 08:00 JST


def test_hora_inexistente_por_cambio_de_horario_se_corre_hacia_adelante_y_la_ambigua_toma_la_primera():
    gap = sched({"kind": "monthly_day", "day": 8, "time": "02:30"})         # EE. UU. adelanta 02:00→03:00 el 8-mar-2026
    assert iso(next_cut_at(gap, "America/New_York", utc(2026, 3, 1))) == "2026-03-08T07:30:00.000Z"     # = 03:30 EDT
    fold = sched({"kind": "monthly_day", "day": 1, "time": "01:30"})        # 1-nov-2026 01:30 ocurre dos veces
    assert iso(next_cut_at(fold, "America/New_York", utc(2026, 10, 20))) == "2026-11-01T05:30:00.000Z"  # la primera (EDT)


# ---------------------------------------------------------------- latest_due_cut
def test_latest_due_cut_devuelve_el_mayor_en_el_intervalo_semiabierto():
    since, now = utc(2026, 11, 1), utc(2026, 12, 20, 12)
    assert iso(latest_due_cut(LUCIA, LIMA, since, now)) == "2026-12-15T23:00:00.000Z"
    assert latest_due_cut(LUCIA, LIMA, utc(2026, 12, 15, 23, 0), now) is None       # since excluido
    assert iso(latest_due_cut(LUCIA, LIMA, utc(2026, 12, 15, 22, 59, 59), now)) == "2026-12-15T23:00:00.000Z"
    assert iso(latest_due_cut(LUCIA, LIMA, since, utc(2026, 12, 15, 23, 0))) == "2026-12-15T23:00:00.000Z"   # now incluido
    assert latest_due_cut(LUCIA, LIMA, utc(2026, 11, 16), utc(2026, 11, 28, 15)) is None          # aún no llegó ninguno


# ---------------------------------------------------------------- pagos propios por vencimiento
RULES = lucia_rules()


def due(cut_at: datetime, covered=frozenset(), first="2026-11"):
    return [(o.key, m) for o, m in obligations_due_at(RULES, LIMA, cut_at, first, covered)]


def test_corte_de_demo_del_28_nov_paga_los_vencidos_de_noviembre_y_no_los_de_diciembre():
    assert due(utc(2026, 11, 28, 15, 0, 10)) == [("rent", "2026-11"), ("phone_internet", "2026-11")]


def test_corte_del_30_nov_paga_los_de_diciembre_y_el_15_dic_ninguno():
    covered = frozenset({("rent", "2026-11"), ("phone_internet", "2026-11")})
    assert due(utc(2026, 11, 30, 23, 0), covered) == [("rent", "2026-12"), ("phone_internet", "2026-12")]
    covered |= {("rent", "2026-12"), ("phone_internet", "2026-12")}
    assert due(utc(2026, 12, 15, 23, 0), covered) == []


def test_nunca_dos_veces_el_mismo_mes_y_un_mes_anterior_sin_cubrir_no_se_arrastra():
    assert due(utc(2026, 11, 28, 15), frozenset({("rent", "2026-11")})) == [("phone_internet", "2026-11")]
    # el corte del 15-dic con noviembre sin cubrir: noviembre no se arrastra; diciembre ya venció o no? vence 5 y 10 < 15
    assert due(utc(2026, 12, 15, 23, 0)) == [("rent", "2026-12"), ("phone_internet", "2026-12")]


def test_no_se_paga_antes_de_la_primera_firma():
    assert due(utc(2026, 11, 28, 15), first="2026-12") == []
    assert due(utc(2026, 11, 30, 23), first="2026-12") == [("rent", "2026-12"), ("phone_internet", "2026-12")]


def test_el_ultimo_corte_antes_del_vencimiento_es_el_que_paga():
    # cortes el 3 y el 15 de cada mes; el alquiler vence el 5
    rules = lucia_rules(cut_schedule={"rules": [{"kind": "monthly_day", "day": 3, "time": "18:00"},
                                                {"kind": "monthly_day", "day": 15, "time": "18:00"}]})

    def at(cut: datetime, covered=frozenset()):
        return {(o.key, m) for o, m in obligations_due_at(rules, LIMA, cut, "2026-11", covered)}

    assert ("rent", "2026-12") in at(utc(2026, 12, 3, 23))                # el 3-dic es el último corte antes del 5
    assert ("rent", "2026-12") not in at(utc(2026, 11, 15, 23))           # el 15-nov: el siguiente corte (3-dic) llega antes del 5
    assert ("rent", "2026-12") in at(utc(2026, 12, 15, 23))               # si no salió el 3, sale en el primero que corre después
    assert ("rent", "2026-12") not in at(utc(2026, 12, 15, 23), frozenset({("rent", "2026-12")}))
    assert ("rent", "2027-01") not in at(utc(2026, 12, 15, 23))           # el 3-ene (corte del calendario) llega antes del 5


@pytest.mark.parametrize("bad", [{"kind": "weekly", "weekday": 8, "time": "18:00"},
                                 {"kind": "weekly", "weekday": 0, "time": "18:00"},
                                 {"kind": "monthly_day", "day": 29, "time": "18:00"},
                                 {"kind": "monthly_day", "day": 0, "time": "18:00"},
                                 {"kind": "month_end", "time": "24:00"}, {"kind": "month_end", "time": "9:00"},
                                 {"kind": "month_end", "time": "18:60"}, {"kind": "yearly", "time": "18:00"}])
def test_reglas_de_corte_invalidas_se_rechazan(bad):
    with pytest.raises(ValueError):
        sched(bad)


def test_el_calendario_admite_de_1_a_4_reglas_y_detecta_duplicadas():
    rule = {"kind": "month_end", "time": "18:00"}
    with pytest.raises(ValueError):
        CutSchedule.model_validate({"rules": []})
    with pytest.raises(ValueError):
        CutSchedule.model_validate({"rules": [rule] * 5})
    assert sched(rule, rule).has_duplicates() and not sched(rule, {**rule, "time": "17:00"}).has_duplicates()
