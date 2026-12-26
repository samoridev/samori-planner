"""Dates and times for a Persian interface: Jalali first, Gregorian second, Persian digits.

The week starts on Saturday, as in the Persian calendar.
"""

from datetime import date, datetime, time, timedelta

import jdatetime

PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

JALALI_MONTHS = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]
GREGORIAN_MONTHS = [
    "ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن",
    "ژوئیه", "اوت", "سپتامبر", "اکتبر", "نوامبر", "دسامبر",
]
# Indexed by Python's weekday(): Monday is 0
WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]
WEEKDAY_LETTERS = ["د", "س", "چ", "پ", "ج", "ش", "ی"]
WEEK_START = 5  # Saturday
# Weekdays in Persian order, Saturday first (values are Python weekday numbers)
WEEK_ORDER = [5, 6, 0, 1, 2, 3, 4]


def fa_digits(value: object) -> str:
    return str(value).translate(PERSIAN_DIGITS)


def jalali(d: date) -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=d)


def jalali_label(d: date | datetime) -> str:
    """Example: شنبه ۵ دی ۱۴۰۵"""
    if isinstance(d, datetime):
        d = d.date()
    j = jalali(d)
    return fa_digits(f"{WEEKDAYS[d.weekday()]} {j.day} {JALALI_MONTHS[j.month - 1]} {j.year}")


def jalali_short(d: date) -> str:
    """Example: ۵ دی"""
    j = jalali(d)
    return fa_digits(f"{j.day} {JALALI_MONTHS[j.month - 1]}")


def gregorian_label(d: date | datetime) -> str:
    """Example: ۲۶ دسامبر ۲۰۲۶"""
    return fa_digits(f"{d.day} {GREGORIAN_MONTHS[d.month - 1]} {d.year}")


def gregorian_short(d: date) -> str:
    return fa_digits(f"{d.day} {GREGORIAN_MONTHS[d.month - 1]}")


def time_fa(t: time) -> str:
    """Example: ۹:۰۵"""
    return fa_digits(f"{t.hour}:{t.minute:02d}")


def duration_fa(minutes: float) -> str:
    """Examples: ۴۵ دقیقه، ۳ ساعت، ۲ ساعت و ۱۵ دقیقه"""
    minutes = int(round(minutes))
    hours, mins = divmod(max(minutes, 0), 60)
    if hours and mins:
        return fa_digits(f"{hours} ساعت و {mins} دقیقه")
    if hours:
        return fa_digits(f"{hours} ساعت")
    return fa_digits(f"{mins} دقیقه")


def hours_fa(minutes: float) -> str:
    """Hours with one decimal place, for statistics. Example: ۱۲٫۵"""
    value = round(minutes / 60, 1)
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return fa_digits(text).replace(".", "٫")


def parse_hhmm(value: str) -> time:
    """'09:30' -> time(9, 30). Raises ValueError for anything else."""
    hours, minutes = value.strip().split(":")[:2]
    return time(int(hours), int(minutes))


def hhmm(t: time) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def week_start(d: date) -> date:
    return d - timedelta(days=(d.weekday() - WEEK_START) % 7)


def week_days(d: date) -> list[date]:
    start = week_start(d)
    return [start + timedelta(days=i) for i in range(7)]


def jalali_month_range(year: int, month: int) -> tuple[date, date]:
    """First and last Gregorian day of a Jalali month."""
    first = jdatetime.date(year, month, 1).togregorian()
    if month == 12:
        nxt = jdatetime.date(year + 1, 1, 1).togregorian()
    else:
        nxt = jdatetime.date(year, month + 1, 1).togregorian()
    return first, nxt - timedelta(days=1)


def jalali_year_range(year: int) -> tuple[date, date]:
    first = jdatetime.date(year, 1, 1).togregorian()
    nxt = jdatetime.date(year + 1, 1, 1).togregorian()
    return first, nxt - timedelta(days=1)


def relative_day(d: date, today: date) -> str:
    delta = (d - today).days
    return {0: "امروز", -1: "دیروز", 1: "فردا"}.get(delta, WEEKDAYS[d.weekday()])


def greeting(now: datetime) -> str:
    hour = now.hour
    if 5 <= hour < 12:
        return "صبح بخیر"
    if 12 <= hour < 17:
        return "روز بخیر"
    if 17 <= hour < 21:
        return "عصر بخیر"
    return "شب بخیر"


def money_fa(usd: float) -> str:
    """A small amount of money in Persian: cents below one dollar, dollars above."""
    if usd <= 0:
        return "بدون هزینه"
    if usd < 1:
        cents = usd * 100
        text = f"{cents:.3f}" if cents < 0.1 else f"{cents:.2f}"
        text = text.rstrip("0").rstrip(".") or "0"
        return fa_digits(text.replace(".", "٫")) + " سنت"
    return fa_digits(f"{usd:.2f}".replace(".", "٫")) + " دلار"
