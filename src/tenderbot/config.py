"""Settings, read from the environment or a .env file."""

from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

API_URL = "https://public-api.prozorro.gov.ua/api/2.5"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", env_ignore_empty=True, extra="ignore"
    )

    bot_token: SecretStr = SecretStr("")
    admin_chat_id: int | None = None
    database_url: str = "sqlite+aiosqlite:///data/tenderbot.db"
    api_url: str = API_URL

    poll_interval: float = 60.0
    backfill_hours: float = 6.0
    detail_concurrency: int = 5
    tz: str = "Europe/Kyiv"

    # A tender is worth sending only while it still accepts offers.
    open_statuses: tuple[str, ...] = ("active.enquiries", "active.tendering")
    # Procedures with no competition: reports of direct contracts and negotiations.
    excluded_types: tuple[str, ...] = ("reporting", "negotiation", "negotiation.quick")

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)


@lru_cache
def get_settings() -> Settings:
    return Settings()
