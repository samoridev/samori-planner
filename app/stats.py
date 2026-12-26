"""Numbers for the Progress page: a week, a Jalali month or a Jalali year."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import practice
from app.dates import (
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
from app.models import CODING_KINDS, DONE, SKIPPED, Attempt, Block, Counter, Routine, RoutineCheck, Task
from app.planner import KIND_LABELS, actual_minutes, planned_minutes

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
    if kind == "week":
        start = week_start(today) + timedelta(days=7 * offset)
        end = start + timedelta(days=6)
        buckets = [
            Bucket(WEEKDAY_LETTERS[d.weekday()], d, d, is_today=d == today)
            for d in (start + timedelta(days=i) for i in range(7))
        ]
        jalali_range = fa_digits(f"{jalali_short(start)} تا {jalali_short(end)}")
        gregorian_range = f"{gregorian_short(start)} تا {gregorian_short(end)}"
        relative = {0: "این هفته", -1: "هفته‌ی پیش"}.get(offset)
        title = relative or jalali_range
        subtitles = [jalali_range, gregorian_range] if relative else [gregorian_range]
    elif kind == "month":
        j = jalali(today)
        month_index = j.year * 12 + (j.month - 1) + offset
        year, month = divmod(month_index, 12)
        month += 1
        start, end = jalali_month_range(year, month)
        buckets = []
        d = start
        while d <= end:
            buckets.append(Bucket(fa_digits(jalali(d).day), d, d, is_today=d == today))
            d += timedelta(days=1)
        title = fa_digits(f"{JALALI_MONTHS[month - 1]} {year}")
        subtitles = [f"{gregorian_short(start)} تا {gregorian_short(end)}"]
    else:
        year = jalali(today).year + offset
        start, end = jalali_year_range(year)
        buckets = []
        for m in range(1, 13):
            m_start, m_end = jalali_month_range(year, m)
            buckets.append(
                Bucket(JALALI_MONTHS[m - 1][:3], m_start, m_end, is_today=m_start <= today <= m_end)
            )
        title = fa_digits(f"سال {year}")
        subtitles = [fa_digits(f"{start.year} تا {end.year}")]
    return Period(kind, offset, start, end, fa_digits(title), subtitles, buckets)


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

    blocks = db.scalars(select(Block).where(Block.day_date >= start, Block.day_date <= end)).all()
    by_kind: dict[str, KindRow] = {}
    for b in blocks:
        planned = planned_minutes(b) if b.status != SKIPPED else 0
        actual = actual_minutes(b)
        row = by_kind.setdefault(b.kind, KindRow(b.kind, KIND_LABELS.get(b.kind, ""), 0, 0))
        row.planned += planned
        row.actual += actual
        if b.day_date <= last_counted:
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
