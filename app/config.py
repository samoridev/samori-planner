"""App settings, read once from environment variables.

Secrets live in a .env file that is never committed (see .env.example).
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
    cookie_secure: bool
    vapid_public_key: str
    vapid_private_key: str
    vapid_subject: str
    version: str


def load_settings() -> Settings:
    return Settings(
        secret_key=os.environ.get("SECRET_KEY", "dev-only-not-secret"),
        password_hash=os.environ.get("APP_PASSWORD_HASH", ""),
        public_url=os.environ.get("PUBLIC_URL", "http://localhost:8000").rstrip("/"),
        timezone=ZoneInfo(os.environ.get("APP_TIMEZONE", "America/New_York")),
        data_dir=Path(os.environ.get("DATA_DIR", "data")),
        cookie_secure=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
        vapid_public_key=os.environ.get("VAPID_PUBLIC_KEY", ""),
        vapid_private_key=os.environ.get("VAPID_PRIVATE_KEY", ""),
        vapid_subject=os.environ.get("VAPID_SUBJECT", "mailto:admin@samori.tech"),
        version=os.environ.get("APP_VERSION", "dev"),
    )


settings = load_settings()
