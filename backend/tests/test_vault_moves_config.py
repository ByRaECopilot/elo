"""Configuración de los movimientos reales: apagado por defecto, topes desde el entorno y nada a medias si falta algo."""

from __future__ import annotations

from dataclasses import replace

import pytest
from cryptography.fernet import Fernet

from apoyo.app import create_app
from apoyo.config import ConfigError, Settings

from .test_vault_moves_api import TOOLS


def test_el_default_es_apagado_y_los_topes_en_cero(monkeypatch):
    for name in ("VAULT_MOVES_ENABLED", "VAULT_FIRST_TIME_CAP", "VAULT_PER_MOVE_CAP", "VAULT_DAILY_CAP", "VAULT_MONTHLY_CAP"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SESSION_SALT", "x" * 20)
    s = Settings.from_env()
    assert s.vault_moves_enabled is False
    assert (s.vault_first_time_cap_minor, s.vault_first_time_count) == (100, 1)
    assert (s.vault_per_move_cap_minor, s.vault_daily_cap_minor, s.vault_monthly_cap_minor) == (0, 0, 0)


def test_los_topes_se_leen_del_entorno_en_centavos(monkeypatch):
    monkeypatch.setenv("SESSION_SALT", "x" * 20)
    for name, value in (("VAULT_FIRST_TIME_CAP", "1.00"), ("VAULT_PER_MOVE_CAP", "5"), ("VAULT_DAILY_CAP", "10.50"),
                        ("VAULT_MONTHLY_CAP", "30.999")):
        monkeypatch.setenv(name, value)
    s = Settings.from_env()
    assert (s.vault_first_time_cap_minor, s.vault_per_move_cap_minor, s.vault_daily_cap_minor,
            s.vault_monthly_cap_minor) == (100, 500, 1050, 3099)       # truncado hacia abajo: nunca se redondea a más


@pytest.mark.parametrize("bad", ["abc", "-1", "NaN", "Infinity"])
def test_un_tope_ilegible_o_negativo_no_arranca(monkeypatch, bad):
    monkeypatch.setenv("SESSION_SALT", "x" * 20)
    monkeypatch.setenv("VAULT_DAILY_CAP", bad)
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_con_el_flag_prendido_falta_algo_y_no_arranca(settings, tmp_path):
    key = Fernet.generate_key().decode()
    on = replace(settings, vault_moves_enabled=True, vault_moves_space_id="sp", belo_write_token_key=key,
                 belo_write_tools=TOOLS, belo_moves_db_path=str(tmp_path / "m.sqlite"))
    on.validate_for_startup()
    for broken in (replace(on, vault_moves_space_id=""), replace(on, belo_write_token_key=""),
                   replace(on, belo_write_tools=""), replace(on, belo_token_key=key)):
        with pytest.raises(ConfigError):
            broken.validate_for_startup()


def test_una_llave_invalida_o_herramientas_invalidas_no_construyen_el_servicio(settings, tmp_path):
    base = replace(settings, vault_moves_enabled=True, vault_moves_space_id="sp", belo_moves_db_path=str(tmp_path / "m.sqlite"),
                   belo_write_token_key=Fernet.generate_key().decode(), belo_write_tools=TOOLS)
    with pytest.raises(ConfigError):
        create_app(replace(base, belo_write_token_key="no-es-una-llave"))
    with pytest.raises(ConfigError):
        create_app(replace(base, belo_write_tools='{"tools": {"initiate": {"name": "x"}}}'))
    assert create_app(base).state.container.vault_moves is not None


def test_el_repr_de_los_ajustes_no_filtra_la_llave_ni_las_herramientas(settings):
    key = Fernet.generate_key().decode()
    text = repr(replace(settings, belo_write_token_key=key, belo_write_tools=TOOLS))
    assert key not in text and "schema_sha256" not in text
