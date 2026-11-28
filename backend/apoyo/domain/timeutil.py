"""Tiempo: ISO-8601 UTC con milisegundos y Z (comparar texto = comparar tiempo)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("datetime sin zona horaria")
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_iso(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def business_month(dt: datetime, timezone: str) -> str:
    return dt.astimezone(ZoneInfo(timezone)).strftime("%Y-%m")


def month_bounds_utc(month: str, timezone: str) -> tuple[str, str]:
    """[inicio, fin) del mes de negocio, en ISO UTC."""
    year, mon = int(month[:4]), int(month[5:7])
    tz = ZoneInfo(timezone)
    start = datetime(year, mon, 1, tzinfo=tz)
    nyear, nmon = (year + 1, 1) if mon == 12 else (year, mon + 1)
    end = datetime(nyear, nmon, 1, tzinfo=tz)
    return iso(start), iso(end)


def local_hhmm(dt: datetime, timezone: str) -> str:
    return dt.astimezone(ZoneInfo(timezone)).strftime("%H:%M")


_WEEKDAYS_ES = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_MONTHS_ES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
MONTH_NAMES_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
                  "noviembre", "diciembre")


def local_stamp(dt: datetime, timezone: str) -> str:
    """«vie 28-nov 18:00» en la zona del espacio."""
    local = dt.astimezone(ZoneInfo(timezone))
    return f"{_WEEKDAYS_ES[local.weekday()]} {local.day}-{_MONTHS_ES[local.month - 1]} {local.strftime('%H:%M')}"


def now_utc() -> datetime:
    return datetime.now(UTC)


__all__ = ["iso", "parse_iso", "business_month", "month_bounds_utc", "local_hhmm", "local_stamp", "MONTH_NAMES_ES",
           "now_utc", "timedelta"]
