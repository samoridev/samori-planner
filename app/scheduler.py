"""Reminders and the nightly backup, checked every 30 seconds inside the app.

Each job has a key (for example "routine:3:2026-12-26") saved in job_runs once it
has run, so a reminder is never sent twice. A reminder that is more than
15 minutes late (the server was down) is skipped instead of arriving at a wrong time.

Every time is read on the clock of the calendar setting (app/clock.py): New York
time with Gregorian dates, Tehran time with Jalali dates.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import agenda, backup, clock, planner, prefs, push, telegram
from app.dates import duration_fa, fa_digits, parse_hhmm, time_fa
from app.db import SessionLocal, utcnow
from app.models import ACTIVE, DONE, PLANNED, JobRun

log = logging.getLogger(__name__)
TICK_SECONDS = 30
GRACE = timedelta(minutes=15)


@dataclass
class Reminder:
    key: str
    title: str
    body: str
    path: str = "/app/"


def _at(day: date, t: time) -> datetime:
    return datetime.combine(day, t, tzinfo=clock.tz())


def _in_window(now: datetime, at: datetime) -> bool:
    return at <= now < at + GRACE


def _has_run(db: Session, key: str) -> bool:
    return db.get(JobRun, key) is not None


def remaining_today(db: Session, today: date) -> int:
    """Number for the app icon badge: blocks and tasks still open today."""
    day = planner.get_day(db, today)
    if day is None:
        return 0
    blocks = sum(b.status in (PLANNED, ACTIVE) for b in planner.shown_blocks(day))
    tasks = sum(not t.done for t in day.tasks)
    return blocks + tasks


def collect_due(db: Session, now: datetime) -> list[Reminder]:
    """Every reminder that should go out right now and has not gone out yet."""
    p = prefs.get_all(db)
    now = now.astimezone(clock.tz())
    today = now.date()
    day = planner.ensure_day(db, today)
    due: list[Reminder] = []

    if p["morning_on"]:
        at = _at(today, parse_hhmm(p["morning_time"]))
        if _in_window(now, at):
            due.append(Reminder(f"morning:{today}", "صبح بخیر", _morning_text(db, day)))

    if p["remind_blocks"]:
        lead = timedelta(minutes=int(p["remind_lead_min"]))
        for block in planner.shown_blocks(day):
            if block.status != PLANNED:
                continue
            if _in_window(now, _at(today, block.start_time) - lead):
                span = f"از {time_fa(block.start_time)} تا {time_fa(block.end_time)}"
                open_tasks = sum(1 for t in day.tasks if t.block_id == block.id and not t.done)
                body = fa_digits(f"{span}، با {open_tasks} کار") if open_tasks else span
                due.append(Reminder(f"block:{block.id}", block.title, body))

    tz = clock.tz()
    for event in agenda.reminder_candidates(db, today):
        at = agenda.remind_at(event, tz)
        if at is not None and _in_window(now, at):
            due.append(
                Reminder(
                    f"event:{event.id}:{at.astimezone(UTC):%Y%m%d%H%M}",  # a new time (or clock) means a new reminder
                    event.title,
                    agenda.reminder_body(event, today),
                    "/app/plans",
                )
            )

    for item in planner.routines_for(db, today):
        r = item.routine
        if r.remind and not item.done and _in_window(now, _at(today, r.time)):
            due.append(Reminder(f"routine:{r.id}:{today}", r.title, "وقتش رسیده."))

    if p["evening_on"]:
        at = _at(today, parse_hhmm(p["evening_time"]))
        if _in_window(now, at):
            due.append(Reminder(f"evening:{today}", "جمع‌بندی امروز", _evening_text(day)))

    if p["weekly_on"] and today.weekday() == 6:  # Sunday
        at = _at(today, parse_hhmm(p["weekly_time"]))
        if _in_window(now, at):
            due.append(
                Reminder(
                    f"weekly:{today}",
                    "مرور هفتگی",
                    "عددهای این هفته را ببین، چند خط یادداشت بنویس و هفته‌ی بعد را بچین.",
                    "/app/review",
                )
            )

    return [r for r in due if not _has_run(db, r.key)]


def _morning_text(db: Session, day) -> str:
    events = [e for e in agenda.for_day(db, day.date) if not e.done]
    plans = [f"ساعت {time_fa(e.time)}: {e.title}" for e in events[:4]]
    blocks = [b for b in planner.shown_blocks(day) if b.status == PLANNED]
    if day.is_rest:
        lines = ["امروز روز استراحت است. از آن لذت ببر."]
    elif not blocks:
        lines = ["امروز بلوکی ثبت نشده است."]
    else:
        minutes = sum(planner.planned_minutes(b) for b in blocks)
        first = blocks[0]
        lines = [
            f"امروز {len(blocks)} بلوک، {duration_fa(minutes)}.",
            f"اولی: {first.title}، ساعت {time_fa(first.start_time)}.",
        ]
    if plans:
        lines.append("برنامه‌ها:")
        lines += plans
    important = [t.title for t in day.tasks if t.important and not t.done][:3]
    if important:
        lines.append("مهم‌ها: " + "، ".join(important))
    return fa_digits("\n".join(lines))


def _evening_text(day) -> str:
    if day.is_rest:
        return "امروز استراحت بود. برای فردا آماده‌ای؟"
    total = len(day.blocks)
    done = sum(b.status == DONE for b in day.blocks)
    return fa_digits(f"{done} از {total} بلوک انجام شد. چه چیزی را امروز تمام کردی؟")


def deliver(db: Session, title: str, body: str, path: str = "/app/", badge: int | None = None) -> dict:
    """Send through every channel that is on. Returns what happened, for logs and tests."""
    p = prefs.get_all(db)
    result = {"push": push.send_to_all(db, title, body, path, badge), "telegram": False}
    if p["telegram_copy"] and prefs.telegram_ready(p):
        try:
            telegram.send_message(p["telegram_token"], p["telegram_chat"], f"{title}\n{body}")
            result["telegram"] = True
        except telegram.TelegramError as exc:
            log.warning("Telegram reminder failed: %s", exc)
    return result


def run_backup(db: Session, send_to_telegram: bool = True) -> dict:
    filename, content = backup.make_backup(db)
    path = backup.save_local(filename, content)
    sent = False
    p = prefs.get_all(db)
    if send_to_telegram and prefs.telegram_ready(p):
        try:
            telegram.send_document(
                p["telegram_token"], p["telegram_chat"], filename, content, "پشتیبان شبانه‌ی برنامه"
            )
            sent = True
        except telegram.TelegramError as exc:
            log.warning("Telegram backup failed: %s", exc)
    _remember(db, "backup:last", replace=True)
    log.info("Backup saved: %s (%d bytes), telegram=%s", path.name, len(content), sent)
    return {"file": path.name, "bytes": len(content), "telegram": sent}


def _remember(db: Session, key: str, replace: bool = False) -> None:
    row = db.get(JobRun, key)
    if row is None:
        db.add(JobRun(key=key))
    elif replace:
        row.ran_at = utcnow()
    db.commit()


def run_once(now: datetime | None = None) -> list[str]:
    """One scheduler tick. Returns the keys of the jobs that ran."""
    ran = []
    with SessionLocal() as db:
        clock.load(db)  # the calendar setting may have changed (Settings, or a restored backup)
        now = (now or clock.now()).astimezone(clock.tz())
        due = collect_due(db, now)
        for reminder in due:
            _remember(db, reminder.key)  # first, so a crash never causes a repeat
        if due:
            badge = remaining_today(db, now.date())
            for reminder in due:
                deliver(db, reminder.title, reminder.body, reminder.path, badge)
                ran.append(reminder.key)

        p = prefs.get_all(db)
        backup_key = f"backup:{now.date()}"
        if (
            p["backup_on"]
            and now.time() >= parse_hhmm(p["backup_time"])
            and not _has_run(db, backup_key)
        ):
            _remember(db, backup_key)
            run_backup(db)
            ran.append(backup_key)
    return ran


async def loop() -> None:
    log.info("Scheduler started")
    while True:
        try:
            await run_in_threadpool(run_once)
        except Exception:
            log.exception("Scheduler tick failed")
        await asyncio.sleep(TICK_SECONDS)
