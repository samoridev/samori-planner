"""The journal: free notes about my day, typed or spoken, with an optional mood."""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agenda import day_relative
from app.clock import short
from app.dates import WEEKDAYS
from app.models import JournalEntry
from app.planner import PlannerError

MOODS = {1: "سخت", 2: "کم‌انرژی", 3: "معمولی", 4: "خوب", 5: "عالی"}
MAX_TEXT = 8000
PAST_DAYS = 30  # an entry can be written for a day up to a month back
PAGE = 20


def clean_text(value: str | None) -> str:
    text = "\n".join(line.rstrip() for line in (value or "").strip().splitlines())
    if not text:
        raise PlannerError("متن یادداشت خالی است.")
    return text[:MAX_TEXT]


def clean_mood(value) -> int | None:
    try:
        mood = int(value)
    except (TypeError, ValueError):
        return None
    return mood if mood in MOODS else None


def clean_date(value, today: date) -> date:
    try:
        d = value if isinstance(value, date) else date.fromisoformat(str(value))
    except ValueError:
        return today
    return d if today - timedelta(days=PAST_DAYS) <= d <= today else today


def add(db: Session, today: date, text: str, d=None, mood=None) -> JournalEntry:
    entry = JournalEntry(date=clean_date(d or today, today), text=clean_text(text), mood=clean_mood(mood))
    db.add(entry)
    db.commit()
    return entry


def update(db: Session, entry: JournalEntry, today: date, text: str, d=None, mood=None) -> None:
    entry.text = clean_text(text)
    if d and str(d) != entry.date.isoformat():  # an old entry keeps its day, however long ago it was
        entry.date = clean_date(d, today)
    entry.mood = clean_mood(mood)
    db.commit()


def page(db: Session, number: int = 0) -> tuple[list[JournalEntry], bool]:
    """Newest first. Returns one page and whether there are older entries."""
    rows = list(
        db.scalars(
            select(JournalEntry)
            .order_by(JournalEntry.date.desc(), JournalEntry.created_at.desc(), JournalEntry.id.desc())
            .offset(max(number, 0) * PAGE)
            .limit(PAGE + 1)
        )
    )
    return rows[:PAGE], len(rows) > PAGE


def date_options(today: date, selected: date | None = None) -> list[tuple[str, str]]:
    days = [today - timedelta(days=i) for i in range(PAST_DAYS + 1)]
    if selected is not None and selected not in days:
        days.append(selected)
    out = []
    for d in days:
        rel = day_relative(d, today)
        weekday = WEEKDAYS[d.weekday()]
        out.append((d.isoformat(), f"{rel}، {short(d)}" if rel == weekday else f"{rel}، {weekday} {short(d)}"))
    return out


def week_facts(db: Session, start: date, end: date) -> dict:
    """For the weekly review: how many entries, and the average mood if any."""
    count, avg = db.execute(
        select(func.count(JournalEntry.id), func.avg(JournalEntry.mood)).where(
            JournalEntry.date >= start, JournalEntry.date <= end
        )
    ).one()
    return {"entries": count or 0, "average_mood_1_to_5": round(float(avg), 1) if avg is not None else None}
