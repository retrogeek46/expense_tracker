from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    data_dir: Path = Path("/data")
    app_password: str = Field(min_length=10)
    secret_key: str = Field(min_length=32)
    cookie_secure: bool = False
    session_days: int = 30
    timezone: str = "Asia/Kolkata"
    max_upload_mb: int = 25
    worker_enabled: bool = True
    review_below: float = 0.85  # anything less certain appears on the Review page

    ollama_url: str = ""
    ollama_model: str = "qwen3:8b"
    ollama_poll_seconds: int = 300
    ollama_timeout_seconds: int = 180

    ntfy_url: str = ""
    ntfy_topic: str = "expenses"
    ntfy_user: str = ""
    ntfy_password: str = ""
    quiet_start: int = 22
    quiet_end: int = 8

    @property
    def db_path(self) -> Path:
        return self.data_dir / "expenses.sqlite3"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "originals"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def local_now() -> datetime:
    return datetime.now(ZoneInfo(get_settings().timezone))


def today() -> date:
    return local_now().date()
