"""The calendar mode: Jalali dates on Tehran time, or Gregorian dates on New York time.

One setting (the "calendar" pref) decides the clock the whole app runs on: what
"today" is, when every reminder fires, and which calendar writes a date first.
Times you saved (a block at 09:00, a plan at 18:30) keep their numbers when the
mode changes; they are read on the new clock from then on.

The mode is kept here in memory: loaded at startup, set when Settings saves it,
and read again on every scheduler tick (a restored backup may change it).
"""

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app import dates


@dataclass(frozen=True)
class Mode:
    key: str
    label: str  # the choice in Settings
    tz: ZoneInfo
    city: str


MODES = {
    "gregorian": Mode("gregorian", "میلادی، به ساعت نیویورک", ZoneInfo("America/New_York"), "نیویورک"),
    "jalali": Mode("jalali", "شمسی، به ساعت تهران", ZoneInfo("Asia/Tehran"), "تهران"),
}
DEFAULT = "gregorian"

_current = MODES[DEFAULT]


def current() -> Mode:
    return _current


def tz() -> ZoneInfo:
    return _current.tz


def is_jalali() -> bool:
    return _current.key == "jalali"


def set_mode(key: str) -> Mode:
    global _current
    _current = MODES.get(key, MODES[DEFAULT])
    return _current


def load(db: Session) -> Mode:
    from app import prefs  # prefs imports models; keep this module light

    return set_mode(prefs.get(db, "calendar"))


def now() -> datetime:
    return datetime.now(_current.tz)


def today() -> date:
    return now().date()


# ---------- Dates written in the active calendar ----------


def label(d: date | datetime, jalali: bool | None = None) -> str:
    """The main date line. Jalali: شنبه ۵ دی ۱۴۰۵. Gregorian: شنبه ۲۶ دسامبر ۲۰۲۶.

    `jalali` picks a calendar other than the active one (the preview in Settings).
    """
    if isinstance(d, datetime):
        d = d.date()
    if is_jalali() if jalali is None else jalali:
        return dates.jalali_label(d)
    return f"{dates.WEEKDAYS[d.weekday()]} {dates.gregorian_label(d)}"


def other_label(d: date | datetime) -> str:
    """The same day in the other calendar, for the small line under the date."""
    if isinstance(d, datetime):
        d = d.date()
    if is_jalali():
        return dates.gregorian_label(d)
    j = dates.jalali(d)
    return dates.fa_digits(f"{j.day} {dates.JALALI_MONTHS[j.month - 1]} {j.year}")


def short(d: date | datetime) -> str:
    """Day and month only. Jalali: ۵ دی. Gregorian: ۲۶ دسامبر."""
    if isinstance(d, datetime):
        d = d.date()
    return dates.jalali_short(d) if is_jalali() else dates.gregorian_short(d)


def day_number(d: date) -> str:
    """The day of the month, for the week strip."""
    return dates.fa_digits(dates.jalali(d).day if is_jalali() else d.day)


def time_of(moment: datetime) -> str:
    """A stored moment (UTC) as a wall-clock time on the active clock."""
    return dates.time_fa(moment.astimezone(_current.tz).time())


def preview(mode: Mode, moment: datetime | None = None) -> str:
    """What the clock says right now in a mode, for Settings: ۱۴:۰۵، شنبه ۵ دی ۱۴۰۵"""
    local = (moment or datetime.now(mode.tz)).astimezone(mode.tz)
    return f"{dates.time_fa(local.time())}، {label(local.date(), jalali=mode.key == 'jalali')}"
