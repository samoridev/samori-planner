"""Database tables.

Planner:   template_blocks -> days -> blocks, tasks
Agenda:    events (one-off plans with a date, a time and a reminder)
Journal:   journal_entries
Habits:    routines, routine_checks
Practice:  exercise_progress, attempts (the exercises themselves are files in app/content)
Progress:  counters (job applications, posts, messages...), week_reviews
AI:        ai_calls (every paid request: tokens, cost, answer; also the answer cache),
           assistant_messages (the chat with the assistant and what it did)
System:    prefs, push_subscriptions, job_runs
"""

import datetime as dt
from typing import Any

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Integer, String, Text, Time
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UTCDateTime, utcnow

# Block kinds. The code is used for colors and statistics; the title is free text.
KINDS = ("python", "portfolio", "jobs", "freelance", "health", "other")
CODING_KINDS = ("python", "portfolio")  # counted as "hours of my own coding"
# Work blocks are left out on rest days; the others (exercise, say) still happen then.
WORK_KINDS = ("python", "portfolio", "jobs", "freelance")

# Block status
PLANNED, ACTIVE, DONE, SKIPPED = "planned", "active", "done", "skipped"


class Pref(Base):
    """One app setting (reminder times, targets...). Defaults live in app/prefs.py."""

    __tablename__ = "prefs"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class TemplateBlock(Base):
    """A block of the default day. New days are copied from the blocks set for their weekday."""

    __tablename__ = "template_blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="other")
    start_time: Mapped[dt.time] = mapped_column(Time)
    end_time: Mapped[dt.time] = mapped_column(Time)
    # Same bits as Routine.weekdays: bit 0 is Monday ... bit 6 is Sunday. 127 = every day.
    weekdays: Mapped[int] = mapped_column(Integer, default=127, server_default="127")

    def runs_on(self, day: dt.date) -> bool:
        return bool(self.weekdays & (1 << day.weekday()))


class Day(Base):
    __tablename__ = "days"
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    is_rest: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)

    blocks: Mapped[list["Block"]] = relationship(
        back_populates="day",
        cascade="all, delete-orphan",
        order_by="(Block.start_time, Block.id)",
    )
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="day",
        cascade="all, delete-orphan",
        order_by="(Task.position, Task.id)",
    )


class Block(Base):
    __tablename__ = "blocks"
    id: Mapped[int] = mapped_column(primary_key=True)
    day_date: Mapped[dt.date] = mapped_column(ForeignKey("days.date", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="other")
    start_time: Mapped[dt.time] = mapped_column(Time)
    end_time: Mapped[dt.time] = mapped_column(Time)
    status: Mapped[str] = mapped_column(String(10), default=PLANNED)
    started_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)

    day: Mapped[Day] = relationship(back_populates="blocks")


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    day_date: Mapped[dt.date] = mapped_column(ForeignKey("days.date", ondelete="CASCADE"), index=True)
    block_id: Mapped[int | None] = mapped_column(ForeignKey("blocks.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(200))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    important: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)
    done_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)

    day: Mapped[Day] = relationship(back_populates="tasks")


class Routine(Base):
    """Something to do on set weekdays at a set time, with a reminder."""

    __tablename__ = "routines"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    time: Mapped[dt.time] = mapped_column(Time)
    # Bit 0 is Monday ... bit 6 is Sunday (Python's weekday()). 127 = every day.
    weekdays: Mapped[int] = mapped_column(Integer, default=127)
    remind: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)

    def runs_on(self, day: dt.date) -> bool:
        return bool(self.weekdays & (1 << day.weekday()))


class RoutineCheck(Base):
    """A routine marked done on a day."""

    __tablename__ = "routine_checks"
    routine_id: Mapped[int] = mapped_column(
        ForeignKey("routines.id", ondelete="CASCADE"), primary_key=True
    )
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    done_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)


class ExerciseProgress(Base):
    """Where I stand on one exercise, including when to review it again."""

    __tablename__ = "exercise_progress"
    exercise_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    solved: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    fails: Mapped[int] = mapped_column(Integer, default=0)
    box: Mapped[int] = mapped_column(Integer, default=0)  # review step, see app/practice.py
    due: Mapped[dt.date | None] = mapped_column(Date)  # next review day, None = no review needed
    solved_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    last_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    last_code: Mapped[str] = mapped_column(Text, default="")


class Attempt(Base):
    __tablename__ = "attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    exercise_id: Mapped[str] = mapped_column(String(80), index=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class Counter(Base):
    """A daily count for a weekly target, for example job applications sent."""

    __tablename__ = "counters"
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0)


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(255))
    auth: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_ok_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)
    # Notifications this phone got since the app was last opened on it: the icon badge.
    unseen: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class JobRun(Base):
    """Remembers that a reminder or backup already ran, so it never runs twice."""

    __tablename__ = "job_runs"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    ran_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)


class WeekReview(Base):
    """My Sunday review of one week (Saturday to Friday): my notes and an optional AI summary."""

    __tablename__ = "week_reviews"
    week_start: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    went_well: Mapped[str] = mapped_column(Text, default="")
    hard: Mapped[str] = mapped_column(Text, default="")
    next_focus: Mapped[str] = mapped_column(Text, default="")
    summary_call_id: Mapped[int | None] = mapped_column(Integer)  # the ai_calls row with the summary
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Event(Base):
    """A one-off plan: an appointment or something to do at a set date and time."""

    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    time: Mapped[dt.time] = mapped_column(Time)
    end_time: Mapped[dt.time | None] = mapped_column(Time)
    title: Mapped[str] = mapped_column(String(120))
    note: Mapped[str] = mapped_column(Text, default="")
    remind_min: Mapped[int | None] = mapped_column(Integer)  # minutes before; None = no reminder
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(12), default="form")  # "form" or "assistant"
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)


class JournalEntry(Base):
    __tablename__ = "journal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    text: Mapped[str] = mapped_column(Text)
    mood: Mapped[int | None] = mapped_column(Integer)  # 1 (hard) ... 5 (great), optional
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AssistantMessage(Base):
    """One message in the chat with the assistant. Assistant messages keep what they did."""

    __tablename__ = "assistant_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    role: Mapped[str] = mapped_column(String(10))  # "user" or "assistant"
    text: Mapped[str] = mapped_column(Text, default="")
    actions: Mapped[Any | None] = mapped_column(JSON)  # see app/assistant.py
    call_id: Mapped[int | None] = mapped_column(Integer)  # the ai_calls row


class AICall(Base):
    """One request to the AI model. Used for cost control, as a cache, and for review."""

    __tablename__ = "ai_calls"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    purpose: Mapped[str] = mapped_column(String(20))  # "feedback", "weekly", "assistant" or "voice"
    subject: Mapped[str] = mapped_column(String(80), default="")  # exercise id, week start...
    cache_key: Mapped[str] = mapped_column(String(64), default="", index=True)
    model: Mapped[str] = mapped_column(String(80))
    prompt_version: Mapped[str] = mapped_column(String(20))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)  # US dollars, as OpenRouter reports it
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    latin_fixes: Mapped[int] = mapped_column(Integer, default=0)  # Latin text moved out of Persian lines
    result: Mapped[Any | None] = mapped_column(JSON)
