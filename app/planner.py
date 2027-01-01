"""The daily planner: days built from a template, blocks, tasks and routines."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock, prefs
from app.db import utcnow
from app.models import (
    ACTIVE,
    DONE,
    KINDS,
    PLANNED,
    SKIPPED,
    WORK_KINDS,
    Block,
    Day,
    Pref,
    Routine,
    RoutineCheck,
    Task,
    TemplateBlock,
)

# The default work day from the project brief (10 hours).
DEFAULT_TEMPLATE = [
    ("پایتون و یادگیری فنی", "python", time(9, 0), time(12, 0)),
    ("پروژه‌های نمونه‌کار", "portfolio", time(13, 0), time(16, 0)),
    ("درخواست کار، لینکدین و شبکه‌سازی", "jobs", time(16, 30), time(18, 30)),
    ("مشتری‌ها و پروژه‌های فریلنس", "freelance", time(19, 0), time(21, 0)),
]
DEFAULT_ROUTINES = [
    ("ورزش و پیاده‌روی", time(7, 30)),
    ("برنامه‌ریزی فردا", time(21, 15)),
]
KIND_LABELS = {
    "python": "یادگیری",
    "portfolio": "نمونه‌کار",
    "jobs": "کاریابی",
    "freelance": "فریلنس",
    "health": "ورزش و سلامتی",
    "other": "دیگر",
}
MAX_TITLE = 120


class PlannerError(ValueError):
    """A user mistake, with a Persian message to show."""


def seed_defaults(db: Session) -> None:
    """Fill an empty database with the default day and two example routines (once)."""
    if db.get(Pref, "_seeded") is not None:
        return
    if not db.scalar(select(TemplateBlock.id).limit(1)):
        for title, kind, start, end in DEFAULT_TEMPLATE:
            db.add(TemplateBlock(title=title, kind=kind, start_time=start, end_time=end))
    if not db.scalar(select(Routine.id).limit(1)):
        for title, at in DEFAULT_ROUTINES:
            db.add(Routine(title=title, time=at))
    db.add(Pref(key="_seeded", value=True))
    db.commit()


# ---------- Validation ----------


def clean_title(value: str, limit: int = MAX_TITLE) -> str:
    title = " ".join((value or "").split())
    if not title:
        raise PlannerError("عنوان خالی است.")
    return title[:limit]


def clean_kind(value: str) -> str:
    return value if value in KINDS else "other"


def check_times(start: time, end: time) -> None:
    if end <= start:
        raise PlannerError("ساعت پایان باید بعد از ساعت شروع باشد.")


# ---------- Days ----------


def template_blocks(db: Session) -> list[TemplateBlock]:
    return list(db.scalars(select(TemplateBlock).order_by(TemplateBlock.start_time, TemplateBlock.id)))


def get_day(db: Session, d: date) -> Day | None:
    return db.get(Day, d)


def ensure_day(db: Session, d: date) -> Day:
    """Return the day, creating it from the template the first time it is needed.

    Only template blocks set for this weekday are copied. On a rest day the work blocks
    are left out, so exercise and the like still show up.
    """
    day = db.get(Day, d)
    if day is not None:
        return day
    rest_days = prefs.get(db, "rest_days")
    day = Day(date=d, is_rest=d.weekday() in rest_days)
    _copy_template(db, day, work=not day.is_rest)
    db.add(day)
    db.commit()
    return day


def _copy_template(db: Session, day: Day, work: bool = True, free: bool = True) -> None:
    for tb in template_blocks(db):
        is_work = tb.kind in WORK_KINDS
        if tb.runs_on(day.date) and ((work and is_work) or (free and not is_work)):
            day.blocks.append(
                Block(title=tb.title, kind=tb.kind, start_time=tb.start_time, end_time=tb.end_time)
            )


def apply_template_block(db: Session, tb: TemplateBlock, from_date: date, also: Day | None = None) -> int:
    """Put a new template block on days that were already built, from `from_date` on.

    Days are built once, on first view, so without this a block added today would only show
    up on days nobody has opened yet. `also` is one more day to include (the day the block
    was added from, even if it is in the past). Rest days get only blocks that are not work,
    the same rule as `ensure_day`. A day that already has the same title at the same start
    time is left alone. Returns how many days got the block. The caller commits.
    """
    days = list(db.scalars(select(Day).where(Day.date >= from_date)))
    if also is not None and all(day.date != also.date for day in days):
        days.append(also)
    count = 0
    for day in days:
        if not tb.runs_on(day.date) or (day.is_rest and tb.kind in WORK_KINDS):
            continue
        if any(b.title == tb.title and b.start_time == tb.start_time for b in day.blocks):
            continue
        day.blocks.append(Block(title=tb.title, kind=tb.kind, start_time=tb.start_time, end_time=tb.end_time))
        count += 1
    return count


def add_template_block(
    db: Session, title: str, kind: str, start: time, end: time, mask: int,
    from_date: date, also: Day | None = None,
) -> TemplateBlock:
    """Add a block that repeats on the weekdays in `mask`, starting with the days already built."""
    check_times(start, end)
    if not mask & 127:
        raise PlannerError("حداقل یک روز را انتخاب کن.")
    tb = TemplateBlock(
        title=clean_title(title), kind=clean_kind(kind), start_time=start, end_time=end, weekdays=mask & 127
    )
    db.add(tb)
    apply_template_block(db, tb, from_date, also)
    db.commit()
    return tb


def set_rest(db: Session, day: Day, rest: bool) -> None:
    day.is_rest = rest
    if not rest and not any(b.kind in WORK_KINDS for b in day.blocks):
        _copy_template(db, day, work=True, free=not day.blocks)
    db.commit()


def shown_blocks(day: Day) -> list[Block]:
    """The blocks that count on this day: on a rest day, only the ones that are not work."""
    if not day.is_rest:
        return list(day.blocks)
    return [b for b in day.blocks if b.kind not in WORK_KINDS]


def is_hidden(block: Block, rest: bool) -> bool:
    """A work block on a day that became a rest day: it is off the page, so it is off the numbers too."""
    return rest and block.kind in WORK_KINDS and block.status != DONE


# ---------- Blocks ----------


def planned_minutes(block: Block) -> int:
    start = block.start_time.hour * 60 + block.start_time.minute
    end = block.end_time.hour * 60 + block.end_time.minute
    return max(end - start, 0)


def actual_minutes(block: Block, now: datetime | None = None) -> int:
    """Real time spent. A block marked done without a timer counts as planned."""
    if block.status == SKIPPED:
        return 0
    if block.started_at and block.finished_at:
        return max(int((block.finished_at - block.started_at).total_seconds() // 60), 0)
    if block.status == ACTIVE and block.started_at:
        now = now or utcnow()
        return max(int((now - block.started_at).total_seconds() // 60), 0)
    if block.status == DONE:
        return planned_minutes(block)
    return 0


def block_action(db: Session, block: Block, action: str) -> None:
    now = utcnow()
    if action == "start":
        # Only one block runs at a time.
        for other in block.day.blocks:
            if other.id != block.id and other.status == ACTIVE:
                other.status, other.finished_at = DONE, now
        block.status, block.started_at, block.finished_at = ACTIVE, now, None
    elif action == "finish":
        block.status, block.finished_at = DONE, (now if block.started_at else None)
    elif action == "done":
        block.status = DONE
    elif action == "skip":
        block.status, block.started_at, block.finished_at = SKIPPED, None, None
    elif action == "reset":
        block.status, block.started_at, block.finished_at = PLANNED, None, None
    else:
        raise PlannerError("کار نامعتبر.")
    db.commit()


def close_forgotten(db: Session, now: datetime) -> int:
    """Finish blocks still running from an earlier day, so a forgotten one does not count hours all night.

    A block ends at its planned end, or, if it was started after that, after its planned length.
    """
    closed = 0
    for block in db.scalars(select(Block).where(Block.status == ACTIVE, Block.day_date < now.date())).all():
        end = datetime.combine(block.day_date, block.end_time, tzinfo=now.tzinfo)
        if block.started_at and end <= block.started_at:
            end = block.started_at + timedelta(minutes=planned_minutes(block))
        if end > now:
            continue  # working past midnight
        block.status, block.finished_at = DONE, (end if block.started_at else None)
        closed += 1
    if closed:
        db.commit()
    return closed


def add_block(db: Session, day: Day, title: str, kind: str, start: time, end: time) -> Block:
    check_times(start, end)
    block = Block(title=clean_title(title), kind=clean_kind(kind), start_time=start, end_time=end)
    day.blocks.append(block)
    day.is_rest = False
    db.commit()
    return block


def update_block(db: Session, block: Block, title: str, kind: str, start: time, end: time) -> None:
    check_times(start, end)
    block.title, block.kind = clean_title(title), clean_kind(kind)
    block.start_time, block.end_time = start, end
    db.commit()


# ---------- Tasks ----------


def add_task(db: Session, day: Day, title: str, block_id: int | None) -> Task:
    if block_id is not None and not any(b.id == block_id for b in day.blocks):
        block_id = None
    position = max((t.position for t in day.tasks), default=0) + 1
    task = Task(title=clean_title(title, 200), block_id=block_id, position=position)
    day.tasks.append(task)
    db.commit()
    return task


def toggle_task(db: Session, task: Task) -> None:
    task.done = not task.done
    task.done_at = utcnow() if task.done else None
    db.commit()


def star_task(db: Session, task: Task) -> None:
    task.important = not task.important
    db.commit()


def move_task_to_next_day(db: Session, task: Task) -> Day:
    """Move an unfinished task to the next day, into a block of the same kind if there is one.

    A task left on a day in the past comes to today, not to another day that is over.
    """
    old_block = next((b for b in task.day.blocks if b.id == task.block_id), None)
    target = ensure_day(db, max(task.day_date + timedelta(days=1), clock.today()))
    block_id = None
    if old_block is not None:
        same_kind = next((b for b in shown_blocks(target) if b.kind == old_block.kind), None)
        block_id = same_kind.id if same_kind else None
    task.day_date, task.block_id = target.date, block_id
    task.position = max((t.position for t in target.tasks), default=0) + 1
    db.commit()
    return target


def left_over(db: Session, today: date, days: int = 14) -> list[Task]:
    """Tasks of the last days that were never ticked, oldest first, to bring to today or close."""
    return list(
        db.scalars(
            select(Task)
            .where(Task.day_date < today, Task.day_date >= today - timedelta(days=days), ~Task.done)
            .order_by(Task.day_date, Task.position, Task.id)
        )
    )


# ---------- Routines ----------


@dataclass
class RoutineToday:
    routine: Routine
    done: bool


def routines_for(db: Session, d: date) -> list[RoutineToday]:
    routines = db.scalars(select(Routine).where(Routine.active).order_by(Routine.time, Routine.id))
    done_ids = set(db.scalars(select(RoutineCheck.routine_id).where(RoutineCheck.date == d)))
    return [RoutineToday(r, r.id in done_ids) for r in routines if r.runs_on(d)]


def toggle_routine(db: Session, routine: Routine, d: date) -> bool:
    check = db.get(RoutineCheck, (routine.id, d))
    if check is None:
        db.add(RoutineCheck(routine_id=routine.id, date=d))
        db.commit()
        return True
    db.delete(check)
    db.commit()
    return False


def weekdays_mask(days: list[int]) -> int:
    mask = 0
    for d in days:
        if 0 <= d <= 6:
            mask |= 1 << d
    return mask


def mask_days(mask: int) -> list[int]:
    return [d for d in range(7) if mask & (1 << d)]


# ---------- Day summary (for the top of the Today page) ----------


@dataclass
class DaySummary:
    total: int
    done: int
    skipped: int
    planned_min: int
    actual_min: int
    tasks_total: int
    tasks_done: int
    current: Block | None
    upcoming: Block | None

    @property
    def percent(self) -> int:
        counted = self.total - self.skipped
        return round(100 * self.done / counted) if counted else 0


def summarize(day: Day, now_local: datetime) -> DaySummary:
    blocks = shown_blocks(day)
    today = now_local.date() == day.date
    clock = now_local.time()
    current = next((b for b in blocks if b.status == ACTIVE), None)
    if current is None and today:
        current = next(
            (b for b in blocks if b.status == PLANNED and b.start_time <= clock < b.end_time), None
        )
    upcoming = None
    if today:
        upcoming = next(
            (b for b in blocks if b.status == PLANNED and b.start_time > clock and b is not current),
            None,
        )
    return DaySummary(
        total=len(blocks),
        done=sum(b.status == DONE for b in blocks),
        skipped=sum(b.status == SKIPPED for b in blocks),
        planned_min=sum(planned_minutes(b) for b in blocks if b.status != SKIPPED),
        actual_min=sum(actual_minutes(b) for b in blocks),
        tasks_total=len(day.tasks),
        tasks_done=sum(t.done for t in day.tasks),
        current=current,
        upcoming=upcoming,
    )
