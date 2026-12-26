"""App settings, read once from environment variables.

Secrets live in a .env file that is never committed (see .env.example).
Settings you change inside the app (reminder times, targets...) live in the
database instead, see app/prefs.py.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    secret_key: str
    password_hash: str
    public_url: str
    timezone: ZoneInfo
    data_dir: Path
    database_url: str
    cookie_secure: bool
    vapid_public_key: str
    vapid_private_key: str
    vapid_subject: str
    version: str
    scheduler_enabled: bool

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    return Settings(
        secret_key=os.environ.get("SECRET_KEY", "dev-only-not-secret"),
        password_hash=os.environ.get("APP_PASSWORD_HASH", ""),
        public_url=os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/"),
        timezone=ZoneInfo(os.environ.get("APP_TIMEZONE", "America/New_York")),
        data_dir=data_dir,
        # PostgreSQL on the server, a SQLite file on the PC (no database to install).
        database_url=os.environ.get("DATABASE_URL") or f"sqlite:///{data_dir.as_posix()}/app.sqlite3",
        cookie_secure=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
        vapid_public_key=os.environ.get("VAPID_PUBLIC_KEY", ""),
        vapid_private_key=os.environ.get("VAPID_PRIVATE_KEY", ""),
        vapid_subject=os.environ.get("VAPID_SUBJECT", "mailto:admin@samori.tech"),
        version=os.environ.get("APP_VERSION", "dev"),
        scheduler_enabled=os.environ.get("SCHEDULER", "on").lower() != "off",
    )


settings = load_settings()
