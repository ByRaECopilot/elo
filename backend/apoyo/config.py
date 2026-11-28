"""Settings tipado con defaults en código. La fuente son variables de entorno; nunca secretos con valor por defecto."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, InvalidOperation


DEFAULT_SESSION_SALT = "dev-salt-change-me"
DEFAULT_ARS_STATIC_RATE = Decimal("1750")
TELEGRAM_MODES = ("off", "polling", "webhook")
_WEBHOOK_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{1,256}")


class ConfigError(RuntimeError):
    """Configuración inválida para el entorno: el backend no arranca."""


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        raise ConfigError(f"{name} debe ser un entero (llegó {raw!r}).") from None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


def _env_money_minor(name: str, default: int) -> int:
    """Monto decimal («1.00») -> centavos enteros. Vacío = `default`; ilegible o negativo = el backend no arranca."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ConfigError(f"{name} debe ser un monto decimal (llegó {raw!r}).") from None
    if not value.is_finite() or value < 0:
        raise ConfigError(f"{name} debe ser un monto no negativo (llegó {raw!r}).")
    return int((value * 100).to_integral_value(rounding=ROUND_DOWN))


@dataclass(frozen=True)
class Settings:
    app_env: str = "prod"                       # 'dev' habilita cookie sin Secure y orígenes locales
    cookie_secure: bool = True
    public_origins: tuple[str, ...] = ()         # Origin permitido para todo POST (vacío = todo POST rechazado)
    db_path: str = "/data/apoyo.sqlite"
    sim_db_path: str = "/data/sim_belo.sqlite"
    kill_switch_file: str = "/data/KILL_SWITCH"
    session_salt: str = DEFAULT_SESSION_SALT     # SESSION_SALT obligatoria y propia en producción
    session_ttl_seconds: int = 12 * 3600

    scheduler_interval_seconds: int = 15
    scheduler_enabled: bool = True
    income_min_minor: int = 1                    # todo ingreso en USD que no sea una ejecución propia es un cobro
    # Reloj de la demo anclado a una fecha (ISO-8601 con zona): arranca en ese instante y avanza en tiempo real. Así
    # las cifras del guion no dependen del día en que se muestra (un corte del último día del mes tras las 18:00 paga
    # los pagos propios de dos meses). Vacío = reloj del sistema.
    demo_clock_start: str | None = None
    sim_yield_month_bps: int = 30                # rendimiento simulado de la meta: 0,30 % del mes, solo se muestra

    balance_timeout_s: float = 5.0
    operator_timeout_s: float = 15.0
    fx_slippage_bps: int = 100

    # Precios
    price_url: str = "https://api.belo.app/public/price"
    ars_pair: str = "USDT/ARS"
    price_timeout_s: float = 3.0
    price_refresh_s: int = 60
    fx_fresh_seconds: int = 300
    fx_fallback_seconds: int = 24 * 3600
    # Tasa fija de ejemplo (fuente `static_fallback`, no es de Belo) cuando no hay ninguna cotización reciente.
    # None => fail-closed (FX_QUOTE_UNAVAILABLE). Se apaga con PRICE_STATIC_FALLBACK=off y, sin variable,
    # al construir el contenedor con un proveedor distinto de `simulated`.
    ars_static_fallback_rate: Decimal | None = DEFAULT_ARS_STATIC_RATE
    sim_fx_rates: dict[str, Decimal] = field(
        default_factory=lambda: {"PEN": Decimal("3.75"), "USD": Decimal("1"), "USDT": Decimal("1"), "USDC": Decimal("1")}
    )

    # LLM
    llm_enabled: bool = True
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    llm_choose_timeout_s: float = 8.0
    llm_daily_call_cap: int = 2000
    llm_space_daily_call_cap: int = 40
    llm_demo_ip_daily_call_cap: int = 30         # por IP que creó los espacios demo: crear más espacios no da más cupo
    llm_owner_reserve: int = 500                 # parte del cupo global que solo pueden gastar los espacios `owner`

    # Telegram (api-contract §5.1). El token y el secreto del webhook no salen nunca en repr ni en logs.
    telegram_mode: str = "off"
    telegram_bot_token: str = field(default="", repr=False)
    telegram_webhook_secret: str = field(default="", repr=False)
    telegram_bot_username: str | None = None
    public_base_url: str = ""
    telegram_text_rate_per_hour: int = 10        # borradores por chat y hora
    telegram_invites_per_demo_space: int = 10    # invitaciones de Telegram que puede emitir un espacio demo en total
    telegram_max_update_bytes: int = 16 * 1024
    telegram_poll_timeout_s: int = 25

    # Cuentas (F-17): proyecto de Firebase cuyo ID token se acepta. None => el inicio de sesión queda apagado y
    # la demo sigue funcionando sola. El projectId es público: no es un secreto.
    firebase_project_id: str | None = None
    login_rate_per_hour: int = 30                # inicios de sesión por IP y hora

    # Conexión de solo lectura al MCP de belo (cuentas owner). Sin BELO_TOKEN_KEY (llave Fernet) la función queda
    # apagada: los tokens nunca se guardan sin cifrar. Los vínculos viven en su PROPIO archivo sqlite, fuera de la
    # huella del registro (database.md §0): activarla no exige recrear el registro.
    belo_token_key: str = field(default="", repr=False)
    belo_link_db_path: str = "/data/belo_link.sqlite"

    # Mover el ahorro a una alcancía real (ADR-0002). Apagado por defecto. Todo vive en `belo_moves.sqlite`, con una
    # llave aparte de la de lectura. Los topes (en centavos) salen del entorno y su default es CERO: sin tope
    # configurado, nada se mueve (salvo el monto «primera vez»). Con el flag prendido, falta de espacio, llave o
    # herramientas = el backend no arranca (nada a medias).
    vault_moves_enabled: bool = False
    vault_moves_space_id: str = ""
    belo_write_token_key: str = field(default="", repr=False)
    belo_moves_db_path: str = "/data/belo_moves.sqlite"
    belo_write_tools: str = field(default="", repr=False)    # JSON: lista blanca de herramientas + hash de su inputSchema
    vault_first_time_cap_minor: int = 100
    vault_first_time_count: int = 1
    vault_per_move_cap_minor: int = 0
    vault_daily_cap_minor: int = 0
    vault_monthly_cap_minor: int = 0
    vault_code_window_minutes: int = 10

    # Abuso de la demo. 300 sesiones/hora por IP: en un evento (hackathon) muchos jurados salen por la misma IP
    # y con 60 los últimos recibían 429 al abrir la demo. Configurable con SESSION_RATE_PER_HOUR.
    session_rate_per_hour: int = 300
    # Reiniciar la demo con una sesión válida tiene su propio tope por IP (RESET_RATE_PER_HOUR): reusar la cookie no
    # evade el límite de altas.
    reset_rate_per_hour: int = 20
    demo_rate_per_10min: int = 30

    # Aviso de faltante: cuántos días antes del vencimiento avisa el scheduler por Telegram (SHORTFALL_NOTICE_DAYS) y
    # dónde guarda las fechas de cobro esperadas y los avisos ya enviados. «:memory:» = sin persistencia (tests).
    shortfall_notice_days: int = 3
    shortfall_db_path: str = ":memory:"

    # Sesiones revocadas (cierre de sesión y reinicio): archivo propio, fuera de la huella del registro.
    session_revocations_db_path: str = ":memory:"

    # Token de operador para el detalle de /api/v1/health (HEALTH_TOKEN). Vacío = el detalle solo se ve desde localhost.
    health_token: str = field(default="", repr=False)

    policy_version: str = "2026-11-28.1"

    def validate_for_startup(self) -> None:
        """En producción el salt debe venir del entorno: con el valor público, `created_ip_hash` (dato personal)
        se revierte por fuerza bruta."""
        if self.app_env == "prod" and self.session_salt.strip() in ("", DEFAULT_SESSION_SALT):
            raise ConfigError("SESSION_SALT falta o es el valor por defecto: con APP_ENV=prod hay que definir "
                              "un valor propio (p. ej. `openssl rand -hex 32`).")
        self._validate_telegram()
        self._validate_vault_moves()

    def _validate_vault_moves(self) -> None:
        if not self.vault_moves_enabled:
            return
        if not self.vault_moves_space_id.strip():
            raise ConfigError("VAULT_MOVES_ENABLED=1 exige VAULT_MOVES_SPACE_ID (un solo espacio habilitado).")
        if not self.belo_write_token_key.strip():
            raise ConfigError("VAULT_MOVES_ENABLED=1 exige BELO_WRITE_TOKEN_KEY (llave Fernet aparte de BELO_TOKEN_KEY).")
        if self.belo_write_token_key.strip() == self.belo_token_key.strip():
            raise ConfigError("BELO_WRITE_TOKEN_KEY debe ser distinta de BELO_TOKEN_KEY: el vínculo de escritura no "
                              "comparte llave con el de lectura.")
        if not self.belo_write_tools.strip():
            raise ConfigError("VAULT_MOVES_ENABLED=1 exige BELO_WRITE_TOOLS (herramientas de escritura y hash de su esquema).")

    def _validate_telegram(self) -> None:
        """Los requisitos del modo elegido faltan => el backend no arranca (nada a medias)."""
        mode = self.telegram_mode
        if mode not in TELEGRAM_MODES:
            raise ConfigError(f"TELEGRAM_MODE debe ser off, polling o webhook (llegó {mode!r}).")
        if mode == "off":
            return
        if not self.telegram_bot_token.strip():
            raise ConfigError(f"TELEGRAM_MODE={mode} exige TELEGRAM_BOT_TOKEN.")
        if mode == "webhook":
            if not _WEBHOOK_SECRET_RE.fullmatch(self.telegram_webhook_secret):
                raise ConfigError("TELEGRAM_MODE=webhook exige TELEGRAM_WEBHOOK_SECRET "
                                  "(1 a 256 caracteres de A-Za-z0-9_-).")
            if not self.public_base_url.startswith("https://"):
                raise ConfigError("TELEGRAM_MODE=webhook exige PUBLIC_BASE_URL con https://.")

    @staticmethod
    def from_env() -> "Settings":
        env = os.environ
        app_env = env.get("APP_ENV", "prod")
        origins_raw = env.get("PUBLIC_ORIGIN", "")
        origins = tuple(o.strip() for o in origins_raw.split(",") if o.strip())
        if not origins and app_env == "dev":
            origins = ("http://localhost:5173", "http://127.0.0.1:5173", "http://localhost", "http://localhost:8000")
        data_dir = env.get("APOYO_DATA_DIR", "/data" if app_env == "prod" else "./data")
        settings = Settings(
            app_env=app_env,
            cookie_secure=False if app_env == "dev" and not _env_bool("COOKIE_SECURE", False) else True,
            public_origins=origins,
            db_path=env.get("APOYO_DB_PATH", f"{data_dir}/apoyo.sqlite"),
            sim_db_path=env.get("APOYO_SIM_DB_PATH", f"{data_dir}/sim_belo.sqlite"),
            kill_switch_file=env.get("KILL_SWITCH_FILE", f"{data_dir}/KILL_SWITCH"),
            session_salt=env.get("SESSION_SALT", DEFAULT_SESSION_SALT),
            scheduler_enabled=_env_bool("SCHEDULER_ENABLED", True),
            demo_clock_start=env.get("DEMO_CLOCK_START") or None,
            llm_enabled=_env_bool("LLM_ENABLED", True),
            llm_model=env.get("LLM_MODEL", "").strip() or "deepseek-chat",
            llm_base_url=env.get("LLM_BASE_URL", "").strip() or "https://api.deepseek.com",
            session_rate_per_hour=_env_int("SESSION_RATE_PER_HOUR", 300),
            health_token=env.get("HEALTH_TOKEN", "").strip(),
            reset_rate_per_hour=_env_int("RESET_RATE_PER_HOUR", 20),
            session_revocations_db_path=env.get("APOYO_SESSION_REVOCATIONS_DB_PATH",
                                                f"{data_dir}/session_revocations.sqlite"),
            telegram_mode=env.get("TELEGRAM_MODE", "off").strip().lower() or "off",
            telegram_bot_token=env.get("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_webhook_secret=env.get("TELEGRAM_WEBHOOK_SECRET", "").strip(),
            telegram_bot_username=(env.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None),
            public_base_url=env.get("PUBLIC_BASE_URL", "").strip().rstrip("/"),
            firebase_project_id=env.get("FIREBASE_PROJECT_ID", "").strip() or None,
            belo_token_key=env.get("BELO_TOKEN_KEY", "").strip(),
            belo_link_db_path=env.get("APOYO_BELO_LINK_DB_PATH", f"{data_dir}/belo_link.sqlite"),
            vault_moves_enabled=_env_bool("VAULT_MOVES_ENABLED", False),
            vault_moves_space_id=env.get("VAULT_MOVES_SPACE_ID", "").strip(),
            belo_write_token_key=env.get("BELO_WRITE_TOKEN_KEY", "").strip(),
            belo_moves_db_path=env.get("APOYO_BELO_MOVES_DB_PATH", f"{data_dir}/belo_moves.sqlite"),
            belo_write_tools=env.get("BELO_WRITE_TOOLS", "").strip(),
            vault_first_time_cap_minor=_env_money_minor("VAULT_FIRST_TIME_CAP", 100),
            vault_first_time_count=_env_int("VAULT_FIRST_TIME_COUNT", 1),
            vault_per_move_cap_minor=_env_money_minor("VAULT_PER_MOVE_CAP", 0),
            vault_daily_cap_minor=_env_money_minor("VAULT_DAILY_CAP", 0),
            vault_monthly_cap_minor=_env_money_minor("VAULT_MONTHLY_CAP", 0),
            vault_code_window_minutes=_env_int("VAULT_MOVE_CODE_WINDOW_MIN", 10),
            shortfall_notice_days=_env_int("SHORTFALL_NOTICE_DAYS", 3),
            shortfall_db_path=env.get("APOYO_SHORTFALL_DB_PATH", f"{data_dir}/shortfall.sqlite"),
            ars_static_fallback_rate=DEFAULT_ARS_STATIC_RATE if _env_bool("PRICE_STATIC_FALLBACK", True) else None,
        )
        settings.validate_for_startup()
        return settings
