"""Numbers for the Progress page: a week, a month or a year (in the active calendar)."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import clock, practice
from app.dates import (
    GREGORIAN_MONTHS,
    JALALI_MONTHS,
    WEEKDAY_LETTERS,
    fa_digits,
    gregorian_short,
    jalali,
    jalali_month_range,
    jalali_short,
    jalali_year_range,
    week_start,
)
from app.models import CODING_KINDS, DONE, SKIPPED, Attempt, Block, Counter, Day, Routine, RoutineCheck, Task
from app.planner import KIND_LABELS, actual_minutes, is_hidden, planned_minutes

PERIODS = ("week", "month", "year")
TARGETS = [
    # key, label, unit
    ("coding_hours", "ساعت کدنویسی خودم", "ساعت"),
    ("applications", "درخواست کار اختصاصی", "درخواست"),
    ("posts", "پست لینکدین", "پست"),
    ("messages", "پیام شخصی به کارفرما یا مشتری", "پیام"),
    ("meetups", "دیدار یا گفت‌وگوی حضوری", "دیدار"),
]
COUNTER_KEYS = [key for key, _, _ in TARGETS if key != "coding_hours"]


@dataclass
class Bucket:
    label: str
    start: date
    end: date
    minutes: int = 0
    coding: int = 0
    is_today: bool = False


@dataclass
class Period:
    kind: str
    offset: int
    start: date
    end: date
    title: str
    subtitles: list[str]  # each one on its own line
    buckets: list[Bucket]


def make_period(kind: str, offset: int, today: date) -> Period:
    """A week, a month or a year around today. Months and years follow the active calendar."""
    if kind == "week":
        start = week_start(today) + timedelta(days=7 * offset)
        end = start + timedelta(days=6)
        buckets = [
            Bucket(WEEKDAY_LETTERS[d.weekday()], d, d, is_today=d == today)
            for d in (start + timedelta(days=i) for i in range(7))
        ]
        main_range = f"{clock.short(start)} تا {clock.short(end)}"
        other_range = f"{_other_short(start)} تا {_other_short(end)}"
        relative = {0: "این هفته", -1: "هفته‌ی پیش"}.get(offset)
        title = relative or main_range
        subtitles = [main_range, other_range] if relative else [other_range]
    elif kind == "month":
        start, end, title = _month(today, offset)
        buckets = []
        d = start
        while d <= end:
            buckets.append(Bucket(clock.day_number(d), d, d, is_today=d == today))
            d += timedelta(days=1)
        subtitles = [f"{_other_short(start)} تا {_other_short(end)}"]
    else:
        if clock.is_jalali():
            year = jalali(today).year + offset
            start, end = jalali_year_range(year)
            months = [(JALALI_MONTHS[m - 1][:3], *jalali_month_range(year, m)) for m in range(1, 13)]
            other = (start.year, end.year)
        else:
            year = today.year + offset
            start, end = date(year, 1, 1), date(year, 12, 31)
            months = [(GREGORIAN_MONTHS_SHORT[m - 1], *_gregorian_month(year, m)) for m in range(1, 13)]
            other = (jalali(start).year, jalali(end).year)
        buckets = [Bucket(name, m_start, m_end, is_today=m_start <= today <= m_end) for name, m_start, m_end in months]
        title = f"سال {year}"
        subtitles = [f"{other[0]} تا {other[1]}"]
    return Period(kind, offset, start, end, fa_digits(title), [fa_digits(x) for x in subtitles], buckets)


GREGORIAN_MONTHS_SHORT = ["ژان", "فور", "مار", "آور", "مه", "ژوئن", "ژوئیه", "اوت", "سپت", "اکت", "نوا", "دسا"]


def _other_short(d: date) -> str:
    """Day and month in the calendar that is not the active one."""
    return gregorian_short(d) if clock.is_jalali() else jalali_short(d)


def _gregorian_month(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return first, nxt - timedelta(days=1)


def _month(today: date, offset: int) -> tuple[date, date, str]:
    """First day, last day and name of the month `offset` months from today's."""
    if clock.is_jalali():
        j = jalali(today)
        year, month = divmod(j.year * 12 + (j.month - 1) + offset, 12)
        start, end = jalali_month_range(year, month + 1)
        return start, end, f"{JALALI_MONTHS[month]} {year}"
    year, month = divmod(today.year * 12 + (today.month - 1) + offset, 12)
    start, end = _gregorian_month(year, month + 1)
    return start, end, f"{GREGORIAN_MONTHS[month]} {year}"


@dataclass
class KindRow:
    kind: str
    label: str
    planned: int
    actual: int


@dataclass
class TargetRow:
    key: str
    label: str
    unit: str
    value: float
    target: float

    @property
    def percent(self) -> int:
        return min(round(100 * self.value / self.target), 100) if self.target else 0


@dataclass
class Stats:
    period: Period
    planned_min: int = 0
    actual_min: int = 0
    coding_min: int = 0
    blocks_total: int = 0
    blocks_done: int = 0
    tasks_total: int = 0
    tasks_done: int = 0
    routines_expected: int = 0
    routines_done: int = 0
    attempts: int = 0
    passed: int = 0
    solved_new: int = 0
    practice_days: int = 0
    kinds: list[KindRow] = field(default_factory=list)
    targets: list[TargetRow] = field(default_factory=list)
    max_bucket: int = 0

    @property
    def blocks_percent(self) -> int:
        return round(100 * self.blocks_done / self.blocks_total) if self.blocks_total else 0

    @property
    def routines_percent(self) -> int:
        return round(100 * self.routines_done / self.routines_expected) if self.routines_expected else 0

    @property
    def success_rate(self) -> int:
        return round(100 * self.passed / self.attempts) if self.attempts else 0


def _bucket_for(buckets: list[Bucket], d: date) -> Bucket | None:
    for b in buckets:
        if b.start <= d <= b.end:
            return b
    return None


def compute(db: Session, period: Period, today: date, tz: ZoneInfo, targets: dict) -> Stats:
    s = Stats(period)
    start, end = period.start, period.end
    last_counted = min(end, today)  # the future has no results yet

    rows = db.execute(
        select(Block, Day.is_rest).join(Day, Block.day_date == Day.date).where(Day.date >= start, Day.date <= end)
    ).all()
    blocks = [block for block, rest in rows if not is_hidden(block, rest)]
    by_kind: dict[str, KindRow] = {}
    for b in blocks:
        planned = planned_minutes(b) if b.status != SKIPPED else 0
        actual = actual_minutes(b)
        row = by_kind.setdefault(b.kind, KindRow(b.kind, KIND_LABELS.get(b.kind, ""), 0, 0))
        row.planned += planned
        row.actual += actual
        if b.day_date <= last_counted or b.status == DONE:  # a block done ahead of its day counts on both sides
            s.planned_min += planned
            s.blocks_total += 1
        s.actual_min += actual
        s.blocks_done += b.status == DONE
        bucket = _bucket_for(period.buckets, b.day_date)
        if bucket:
            bucket.minutes += actual
            if b.kind in CODING_KINDS:
                bucket.coding += actual
        if b.kind in CODING_KINDS:
            s.coding_min += actual
    order = list(KIND_LABELS)
    s.kinds = sorted(by_kind.values(), key=lambda r: order.index(r.kind) if r.kind in order else 99)
    s.max_bucket = max((b.minutes for b in period.buckets), default=0)

    s.tasks_total = db.scalar(
        select(func.count(Task.id)).where(Task.day_date >= start, Task.day_date <= end)
    ) or 0
    s.tasks_done = db.scalar(
        select(func.count(Task.id)).where(Task.day_date >= start, Task.day_date <= end, Task.done)
    ) or 0

    # Routines (they run on rest days too): how many were due so far, how many got done.
    routines = db.scalars(select(Routine).where(Routine.active)).all()
    d = start
    while d <= last_counted:
        for r in routines:
            if r.runs_on(d) and r.created_at.astimezone(tz).date() <= d:
                s.routines_expected += 1
        d += timedelta(days=1)
    s.routines_done = db.scalar(
        select(func.count()).select_from(RoutineCheck).where(
            RoutineCheck.date >= start, RoutineCheck.date <= end
        )
    ) or 0
    s.routines_done = min(s.routines_done, s.routines_expected) if s.routines_expected else s.routines_done

    since = datetime.combine(start, datetime.min.time(), tzinfo=tz)
    until = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=tz)
    attempts = db.scalars(
        select(Attempt).where(Attempt.created_at >= since, Attempt.created_at < until)
    ).all()
    s.attempts = len(attempts)
    s.passed = sum(a.passed for a in attempts)
    s.practice_days = len({a.created_at.astimezone(tz).date() for a in attempts if a.passed})
    progress = practice.progress_map(db)
    s.solved_new = sum(
        1 for p in progress.values() if p.solved_at and since <= p.solved_at < until
    )

    counts = dict(
        db.execute(
            select(Counter.key, func.sum(Counter.value))
            .where(Counter.date >= start, Counter.date <= end)
            .group_by(Counter.key)
        ).all()
    )
    weeks = max(round(((end - start).days + 1) / 7), 1)
    for key, label, unit in TARGETS:
        target = float(targets.get(key, 0)) * weeks
        value = s.coding_min / 60 if key == "coding_hours" else float(counts.get(key, 0) or 0)
        s.targets.append(TargetRow(key, label, unit, value, target))
    return s


def bump_counter(db: Session, key: str, day: date, delta: int) -> int:
    if key not in COUNTER_KEYS:
        raise KeyError(key)
    row = db.get(Counter, (day, key))
    if delta < 0 and (row is None or row.value == 0):
        # Nothing to take from today: correct the latest earlier day of this week instead.
        row = db.scalar(
            select(Counter)
            .where(Counter.key == key, Counter.date >= week_start(day), Counter.date < day, Counter.value > 0)
            .order_by(Counter.date.desc())
            .limit(1)
        )
        if row is None:
            return 0
    if row is None:
        row = Counter(date=day, key=key, value=0)
        db.add(row)
    row.value = max(row.value + delta, 0)
    db.commit()
    return row.value


def week_counter_totals(db: Session, today: date) -> dict[str, int]:
    start = week_start(today)
    rows = db.execute(
        select(Counter.key, func.sum(Counter.value))
        .where(Counter.date >= start, Counter.date <= start + timedelta(days=6))
        .group_by(Counter.key)
    ).all()
    return {k: int(v or 0) for k, v in rows}
