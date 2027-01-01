"""One-off plans (events): an appointment or a thing to do at a set date and time.

The template and routines cover what repeats; this covers "tomorrow at 10, the dentist".
Each plan can have one reminder, sent by the scheduler some minutes before it starts,
and can be added to the iPhone Calendar as an .ics file, whose alert the phone itself
schedules (it works even when the server or the internet is down).
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock, dates
from app.models import Day, Event, Task
from app.planner import PlannerError, clean_title, ensure_day

# Reminder choices, minutes before the start. None = no reminder.
REMIND_CHOICES = {
    None: "بدون یادآوری",
    0: "سر وقت",
    5: "۵ دقیقه قبل",
    10: "۱۰ دقیقه قبل",
    15: "۱۵ دقیقه قبل",
    30: "۳۰ دقیقه قبل",
    60: "یک ساعت قبل",
    120: "دو ساعت قبل",
    1440: "یک روز قبل",
}
PAST_DAYS = 30  # how far back a plan may be dated
FUTURE_DAYS = 366
DATE_CHOICES = 90  # days offered in the date picker
MAX_NOTE = 1000


# ---------- Validation ----------


def clean_date(value: str | date, today: date, past: int = PAST_DAYS, future: int = FUTURE_DAYS) -> date:
    try:
        d = value if isinstance(value, date) else date.fromisoformat(str(value).strip())
    except ValueError:
        raise PlannerError("تاریخ نامعتبر است.") from None
    if not today - timedelta(days=past) <= d <= today + timedelta(days=future):
        raise PlannerError("این تاریخ خیلی دور است.")
    return d


def clean_time(value: str | time | None, required: bool = True) -> time | None:
    if isinstance(value, time):
        return value.replace(second=0, microsecond=0)
    if not value or not str(value).strip():
        if required:
            raise PlannerError("ساعت را وارد کن.")
        return None
    try:
        return dates.parse_hhmm(str(value))
    except ValueError:
        raise PlannerError("ساعت نامعتبر است.") from None


def clean_remind(value) -> int | None:
    """A reminder choice, or the closest one."""
    if value is None or value == "" or value == "none":
        return None
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    if minutes < 0:
        return None
    choices = [c for c in REMIND_CHOICES if c is not None]
    return min(choices, key=lambda c: (abs(c - minutes), c))


def clean_note(value: str | None) -> str:
    return (value or "").strip()[:MAX_NOTE]


def _check_end(start: time, end: time | None) -> None:
    if end is not None and end <= start:
        raise PlannerError("ساعت پایان باید بعد از ساعت شروع باشد.")


# ---------- Changes ----------


def add(db: Session, today: date, *, d, at, title: str, end=None, note: str = "", remind=None,
        source: str = "form") -> Event:
    event = Event(
        date=clean_date(d, today),
        time=clean_time(at),
        end_time=clean_time(end, required=False),
        title=clean_title(title),
        note=clean_note(note),
        remind_min=clean_remind(remind),
        source=source,
    )
    _check_end(event.time, event.end_time)
    db.add(event)
    db.commit()
    return event


def _same_length(event: Event, start: time) -> time | None:
    """The end for a plan moved to another hour: as long as before, or open if it would pass midnight."""
    length = datetime.combine(event.date, event.end_time) - datetime.combine(event.date, event.time)
    end = datetime.combine(event.date, start) + length
    return end.time() if end.date() == event.date else None


def update(db: Session, event: Event, today: date, **changes) -> None:
    """Change only the fields given. Raises PlannerError and leaves the plan as it was."""
    new = {
        "date": clean_date(changes["d"], today) if "d" in changes else event.date,
        "time": clean_time(changes["at"]) if "at" in changes else event.time,
        "end_time": clean_time(changes["end"], required=False) if "end" in changes else event.end_time,
        "title": clean_title(changes["title"]) if "title" in changes else event.title,
        "note": clean_note(changes["note"]) if "note" in changes else event.note,
        "remind_min": clean_remind(changes["remind"]) if "remind" in changes else event.remind_min,
    }
    if "at" in changes and "end" not in changes and event.end_time is not None:
        new["end_time"] = _same_length(event, new["time"])
    _check_end(new["time"], new["end_time"])
    for key, value in new.items():
        setattr(event, key, value)
    db.commit()


def toggle_done(db: Session, event: Event) -> None:
    event.done = not event.done
    db.commit()


def snapshot(event: Event) -> dict:
    """The plan as plain values, to put it back after an undo."""
    return {
        "date": event.date.isoformat(),
        "time": dates.hhmm(event.time),
        "end_time": dates.hhmm(event.end_time) if event.end_time else None,
        "title": event.title,
        "note": event.note,
        "remind_min": event.remind_min,
        "done": event.done,
    }


def restore(event: Event, data: dict) -> None:
    event.date = date.fromisoformat(data["date"])
    event.time = dates.parse_hhmm(data["time"])
    event.end_time = dates.parse_hhmm(data["end_time"]) if data.get("end_time") else None
    event.title, event.note = data["title"], data.get("note", "")
    event.remind_min, event.done = data.get("remind_min"), bool(data.get("done"))


# ---------- Reading ----------


def for_day(db: Session, d: date) -> list[Event]:
    return list(db.scalars(select(Event).where(Event.date == d).order_by(Event.time, Event.id)))


def between(db: Session, start: date, end: date) -> list[Event]:
    return list(
        db.scalars(
            select(Event).where(Event.date >= start, Event.date <= end).order_by(Event.date, Event.time, Event.id)
        )
    )


@dataclass
class DayPlans:
    date: date
    relative: str
    label: str
    events: list[Event] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)


def agenda(db: Session, start: date, end: date, today: date) -> list[DayPlans]:
    """Plans and that day's tasks, for each day from start to end that has any."""
    days: dict[date, DayPlans] = {}

    def group(d: date) -> DayPlans:
        if d not in days:
            days[d] = DayPlans(d, day_relative(d, today), clock.label(d))
        return days[d]

    for event in between(db, start, end):
        group(event.date).events.append(event)
    tasks = db.scalars(
        select(Task).where(Task.day_date >= start, Task.day_date <= end).order_by(Task.day_date, Task.position, Task.id)
    )
    for task in tasks:
        group(task.day_date).tasks.append(task)
    return [days[d] for d in sorted(days)]


def day_relative(d: date, today: date) -> str:
    delta = (d - today).days
    if delta == 2:
        return "پس‌فردا"
    if delta in (-1, 0, 1):
        return dates.relative_day(d, today)
    return dates.WEEKDAYS[d.weekday()]


def date_options(today: date, selected: date | None = None, days: int = DATE_CHOICES) -> list[tuple[str, str]]:
    """Choices for the date picker, in Persian: "فردا، یکشنبه ۷ دی"."""
    out = []
    picked = [today + timedelta(days=i) for i in range(days)]
    if selected is not None and selected not in picked:
        picked = sorted([selected, *picked])
    for d in picked:
        rel = day_relative(d, today)
        weekday = dates.WEEKDAYS[d.weekday()]
        short = clock.short(d)
        label = f"{rel}، {short}" if rel == weekday else f"{rel}، {weekday} {short}"
        out.append((d.isoformat(), label))
    return out


def add_task(db: Session, d: date, title: str) -> Task:
    """A thing to do on a day with no set time: it shows up on that day's page."""
    day: Day = ensure_day(db, d)
    position = max((t.position for t in day.tasks), default=0) + 1
    task = Task(title=clean_title(title, 200), position=position)
    day.tasks.append(task)
    db.commit()
    return task


# ---------- Reminders ----------


def start_of(event: Event, tz: ZoneInfo) -> datetime:
    return datetime.combine(event.date, event.time, tzinfo=tz)


def remind_at(event: Event, tz: ZoneInfo) -> datetime | None:
    if event.remind_min is None:
        return None
    return start_of(event, tz) - timedelta(minutes=event.remind_min)


def reminder_candidates(db: Session, today: date) -> list[Event]:
    """Plans whose reminder could fall today: today's and tomorrow's (for "a day before")."""
    rows = db.scalars(
        select(Event).where(
            Event.date >= today, Event.date <= today + timedelta(days=1), Event.remind_min.is_not(None), ~Event.done
        )
    )
    return list(rows)


def reminder_body(event: Event, today: date) -> str:
    when = "امروز" if event.date == today else day_relative(event.date, today)
    span = f"{dates.time_fa(event.time)} تا {dates.time_fa(event.end_time)}" if event.end_time else dates.time_fa(event.time)
    body = f"{when}، ساعت {span}"
    first_line = event.note.splitlines()[0].strip() if event.note.strip() else ""
    return f"{body}\n{first_line}" if first_line else body


# ---------- iPhone Calendar (.ics) ----------


def _ics_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Lines longer than 75 bytes continue on the next line after a space (RFC 5545)."""
    out, current = [], ""
    for ch in line:
        limit = 75 if not out else 74
        if len((current + ch).encode()) > limit:
            out.append(current)
            current = ch
        else:
            current += ch
    out.append(current)
    return "\r\n ".join(out)


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ics(event: Event, tz: ZoneInfo, host: str = "samori.tech") -> str:
    start = start_of(event, tz)
    end = datetime.combine(event.date, event.end_time, tzinfo=tz) if event.end_time else start + timedelta(minutes=30)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//SAMORI//Daily Planner//FA",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:plan-{event.id}@{host}",
        f"DTSTAMP:{_utc(datetime.now(timezone.utc))}",
        f"DTSTART:{_utc(start)}",
        f"DTEND:{_utc(end)}",
        f"SUMMARY:{_ics_escape(event.title)}",
    ]
    if event.note:
        lines.append(f"DESCRIPTION:{_ics_escape(event.note)}")
    if event.remind_min is not None:
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{_ics_escape(event.title)}",
            f"TRIGGER:-PT{event.remind_min}M",
            "END:VALARM",
        ]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
