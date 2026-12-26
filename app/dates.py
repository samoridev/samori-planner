"""Persian (Jalali) and Gregorian date labels, written with Persian digits."""

from datetime import datetime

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
# Python's weekday(): Monday is 0
WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]


def fa_digits(value: object) -> str:
    return str(value).translate(PERSIAN_DIGITS)


def jalali_label(moment: datetime) -> str:
    """Example: شنبه ۵ دی ۱۴۰۵"""
    j = jdatetime.date.fromgregorian(date=moment.date())
    weekday = WEEKDAYS[moment.weekday()]
    return fa_digits(f"{weekday} {j.day} {JALALI_MONTHS[j.month - 1]} {j.year}")


def gregorian_label(moment: datetime) -> str:
    """Example: ۲۶ دسامبر ۲۰۲۶"""
    month = GREGORIAN_MONTHS[moment.month - 1]
    return fa_digits(f"{moment.day} {month} {moment.year}")
