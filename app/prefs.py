"""Settings that are changed inside the app (Settings page), stored in the prefs table.

Every key has a default here, so a missing row simply means "use the default".
"""

from typing import Any

from sqlalchemy.orm import Session

from app.models import Pref

# Weekday numbers follow Python: Monday = 0 ... Sunday = 6.
DEFAULTS: dict[str, Any] = {
    "rest_days": [5],  # Saturday
    # "gregorian": Gregorian dates on New York time; "jalali": Jalali dates on Tehran time.
    # Decides "today", every reminder and how dates are written. See app/clock.py.
    "calendar": "gregorian",
    # "light" (like samori.tech), "dark", or "auto" (as the phone is). See app/look.py.
    "look": "light",
    # The design: "sky", "silk", "color" or "plain". See app/look.py.
    "scene": "sky",
    # Reminders
    "remind_blocks": True,
    "remind_lead_min": 0,  # minutes before a block starts
    "morning_on": True,
    "morning_time": "08:30",
    "evening_on": True,
    "evening_time": "21:30",
    "weekly_on": True,  # weekly review, on Sunday
    "weekly_time": "18:00",
    "telegram_copy": False,  # send every reminder to Telegram as well
    "telegram_token": "",
    "telegram_chat": "",
    "telegram_bot": "",  # the bot's @username, shown in Settings
    # Weekly targets (from the project brief)
    "targets": {"coding_hours": 20, "applications": 12, "posts": 5, "messages": 25, "meetups": 1},
    # Practice
    "practice_goal": 3,  # exercises a day
    "start_level": 1,
    "unlock_all": False,
    # Backup
    "backup_on": True,
    "backup_time": "03:00",
    # AI (OpenRouter): feedback, weekly summary, assistant, voice. See app/ai.py.
    "ai_key": "",
    "ai_model": "deepseek/deepseek-v4.1-flash-1214",
    "ai_stt_model": "openai/gpt-4o-mini-transcribe",  # voice to text
    "ai_daily_limit": 60,  # requests a day, all kinds together
    "ai_monthly_budget": 1.0,  # US dollars a calendar month: the real cap on spending
    # Plans
    "plan_remind_min": 30,  # default reminder for a new plan, minutes before
}

# Never put these in backups or send them back to the page.
SECRET_KEYS = {"telegram_token", "ai_key"}

TIME_KEYS = ("morning_time", "evening_time", "weekly_time", "backup_time")


def get_all(db: Session) -> dict[str, Any]:
    values = {key: (dict(v) if isinstance(v, dict) else v) for key, v in DEFAULTS.items()}
    for row in db.query(Pref).all():
        if row.key in DEFAULTS:
            values[row.key] = row.value
    return values


def get(db: Session, key: str) -> Any:
    row = db.get(Pref, key)
    return row.value if row is not None else DEFAULTS[key]


def set_many(db: Session, changes: dict[str, Any]) -> None:
    for key, value in changes.items():
        if key not in DEFAULTS:
            raise KeyError(key)
        row = db.get(Pref, key)
        if row is None:
            db.add(Pref(key=key, value=value))
        else:
            row.value = value
    db.commit()


def telegram_ready(values: dict[str, Any]) -> bool:
    return bool(values.get("telegram_token") and values.get("telegram_chat"))
