from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from pydantic_settings import BaseSettings, SettingsConfigDict

IST = ZoneInfo("Asia/Kolkata")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite:///./rescueos.db"

    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_rate_limit_per_min: int = 30
    tms_timeout_seconds: float = 12.0

    enable_eval_hooks: bool = True

    llm_provider: str = "gemini"  # none | gemini | openai
    gemini_api_key: str = ""
    openai_api_key: str = ""
    llm_model: str = "gemini-3.5-flash-lite"

    reminder_delay_minutes: int = 30
    rto_cost_inr: float = 175.0
    messaging_cost_per_conv_inr: float = 0.35

    pilot_pack_dir: str = "pilot_pack"


settings = Settings()


def now_ist() -> datetime:
    return datetime.now(IST)


def valid_reattempt_dates(ref_date: date | None = None) -> list[date]:
    """Return valid IST reattempt dates: today..today+3 excluding Sundays."""
    base = ref_date or now_ist().date()
    return [base + timedelta(days=offset) for offset in range(0, 4) if (base + timedelta(days=offset)).weekday() != 6]


def resolve_reattempt_date(day_offset: int, ref_date: date | None = None) -> tuple[date, bool]:
    """
    Resolve a requested day_offset (0..3) into a valid non-Sunday IST date.
    Returns (resolved_date, shifted_from_sunday).
    """
    base = ref_date or now_ist().date()
    clamped = max(0, min(3, day_offset))
    candidate = base + timedelta(days=clamped)
    if candidate.weekday() != 6:
        return candidate, False

    # Sunday is disallowed by TMS; shift forward to Monday if within +3 window, else backward to Saturday
    if clamped + 1 <= 3:
        return base + timedelta(days=clamped + 1), True
    return base + timedelta(days=clamped - 1), True


PILOT_BRANDS = [
    "The Souled Store",
    "Bombay Shaving Co",
    "boAt",
    "Lenskart Lite",
    "Sugar Cosmetics",
    "Snitch",
    "Wakefit",
    "Bewakoof",
    "Plum",
    "Mamaearth",
]
