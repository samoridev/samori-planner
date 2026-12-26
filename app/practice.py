"""Python practice: the learning path (files in app/content/python) and my progress on it.

Each topic file has a short lesson and a few exercises of three kinds:
  predict  read code, pick what it prints (no typing, good on a phone)
  parsons  put shuffled lines of code in the right order
  code     write or fix code; checks run in the phone's browser with Pyodide

Review: an exercise I got wrong comes back after 1, 3, 7 and 21 days,
moving one step further each time I solve it again (a simple Leitner box).
"""

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Attempt, ExerciseProgress

CONTENT_DIR = Path(__file__).parent / "content" / "python"
REVIEW_DAYS = [1, 3, 7, 21]
UNLOCK_SHARE = 0.6  # solve 60% of a level to open the next one
KINDS = ("predict", "parsons", "code")


@dataclass
class Part:
    kind: str  # "p", "code" or "note"
    text: str


@dataclass
class Check:
    label: str
    expr: str


@dataclass
class Exercise:
    id: str
    topic_id: str
    kind: str
    title: str
    prompt: list[Part]
    explain: list[Part]
    code: str = ""  # predict: the code to read
    options: list[str] = field(default_factory=list)
    answer: int = 0
    lines: list[str] = field(default_factory=list)  # parsons: the right order
    distractors: list[str] = field(default_factory=list)
    setup: str = ""  # code: hidden data that runs before my code
    starter: str = ""
    solution: str = ""
    hints: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)


@dataclass
class Topic:
    id: str
    level: int
    order: int
    title: str
    summary: str
    minutes: int
    lesson: list[Part]
    exercises: list[Exercise]


@dataclass
class Level:
    n: int
    title: str
    summary: str
    topics: list[Topic] = field(default_factory=list)

    @property
    def exercise_ids(self) -> list[str]:
        return [e.id for t in self.topics for e in t.exercises]


@dataclass
class Catalog:
    levels: list[Level]
    topics: dict[str, Topic]
    exercises: dict[str, Exercise]


# ---------- Loading the content files ----------

FENCE = re.compile(r"```[a-z]*\n(.*?)\n```", re.S)


def parse_text(text: str) -> list[Part]:
    """Paragraphs, ```code blocks``` and "> " notes. Code always gets its own block."""
    parts: list[Part] = []
    pos = 0
    for match in FENCE.finditer(text or ""):
        parts += _paragraphs(text[pos : match.start()])
        parts.append(Part("code", match.group(1)))
        pos = match.end()
    parts += _paragraphs((text or "")[pos:])
    return parts


def _paragraphs(chunk: str) -> list[Part]:
    out = []
    for para in re.split(r"\n\s*\n", chunk.strip()):
        para = " ".join(line.strip() for line in para.strip().splitlines())
        if not para:
            continue
        if para.startswith("> "):
            out.append(Part("note", para[2:].strip()))
        else:
            out.append(Part("p", para))
    return out


def _exercise(raw: dict, topic_id: str) -> Exercise:
    kind = raw["kind"]
    if kind not in KINDS:
        raise ValueError(f"{raw['id']}: unknown kind {kind}")
    return Exercise(
        id=raw["id"],
        topic_id=topic_id,
        kind=kind,
        title=raw["title"],
        prompt=parse_text(raw.get("prompt", "")),
        explain=parse_text(raw.get("explain", "")),
        code=raw.get("code", "").strip("\n"),
        options=raw.get("options", []),
        answer=raw.get("answer", 0),
        lines=raw.get("lines", []),
        distractors=raw.get("distractors", []),
        setup=raw.get("setup", "").strip("\n"),
        starter=raw.get("starter", "").strip("\n"),
        solution=raw.get("solution", "").strip("\n"),
        hints=raw.get("hints", []),
        checks=[Check(c["label"], c["expr"]) for c in raw.get("check", [])],
    )


@cache
def catalog() -> Catalog:
    meta = tomllib.loads((CONTENT_DIR / "levels.toml").read_text(encoding="utf-8"))
    levels = {lv["n"]: Level(lv["n"], lv["title"], lv["summary"]) for lv in meta["level"]}
    topics: dict[str, Topic] = {}
    exercises: dict[str, Exercise] = {}
    for path in sorted(CONTENT_DIR.glob("l[0-9]-*.toml")):
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        topic = Topic(
            id=raw["id"],
            level=raw["level"],
            order=raw["order"],
            title=raw["title"],
            summary=raw["summary"],
            minutes=raw.get("minutes", 15),
            lesson=parse_text(raw.get("lesson", "")),
            exercises=[_exercise(e, raw["id"]) for e in raw.get("exercise", [])],
        )
        if topic.id in topics:
            raise ValueError(f"duplicate topic id {topic.id}")
        topics[topic.id] = topic
        for ex in topic.exercises:
            if ex.id in exercises:
                raise ValueError(f"duplicate exercise id {ex.id}")
            exercises[ex.id] = ex
        levels[topic.level].topics.append(topic)
    for level in levels.values():
        level.topics.sort(key=lambda t: t.order)
    return Catalog(sorted(levels.values(), key=lambda lv: lv.n), topics, exercises)


# ---------- Progress ----------


def progress_map(db: Session) -> dict[str, ExerciseProgress]:
    return {p.exercise_id: p for p in db.scalars(select(ExerciseProgress))}


def record_attempt(db: Session, exercise_id: str, passed: bool, code: str, today: date) -> ExerciseProgress:
    if exercise_id not in catalog().exercises:
        raise KeyError(exercise_id)
    now = utcnow()
    prog = db.get(ExerciseProgress, exercise_id)
    if prog is None:
        prog = ExerciseProgress(exercise_id=exercise_id, attempts=0, fails=0, box=0, solved=False)
        db.add(prog)
    prog.attempts += 1
    prog.last_at = now
    if code:
        prog.last_code = code[:20000]

    if passed:
        if not prog.solved:
            prog.solved, prog.solved_at = True, now
            if prog.fails:
                prog.box, prog.due = 1, today + timedelta(days=REVIEW_DAYS[0])
        elif prog.due is not None and prog.due <= today:
            prog.box += 1
            prog.due = None if prog.box > len(REVIEW_DAYS) else today + timedelta(days=REVIEW_DAYS[prog.box - 1])
    else:
        prog.fails += 1
        if prog.solved:  # forgot it: start the review steps again
            prog.box, prog.due = 1, today + timedelta(days=REVIEW_DAYS[0])

    db.add(Attempt(exercise_id=exercise_id, passed=passed, created_at=now))
    db.commit()
    return prog


def due_reviews(db: Session, today: date) -> list[Exercise]:
    known = catalog().exercises
    rows = db.scalars(
        select(ExerciseProgress)
        .where(ExerciseProgress.due.is_not(None), ExerciseProgress.due <= today)
        .order_by(ExerciseProgress.due)
    )
    return [known[r.exercise_id] for r in rows if r.exercise_id in known]


@dataclass
class LevelState:
    level: Level
    total: int
    solved: int
    unlocked: bool

    @property
    def coming_soon(self) -> bool:
        return self.total == 0

    @property
    def percent(self) -> int:
        return round(100 * self.solved / self.total) if self.total else 0


def level_states(db: Session, start_level: int, unlock_all: bool) -> list[LevelState]:
    progress = progress_map(db)
    states: list[LevelState] = []
    previous_ok = True
    for level in catalog().levels:
        ids = level.exercise_ids
        solved = sum(1 for i in ids if progress.get(i) and progress[i].solved)
        unlocked = unlock_all or level.n <= start_level or previous_ok
        states.append(LevelState(level, len(ids), solved, unlocked and bool(ids)))
        previous_ok = unlocked and bool(ids) and solved >= UNLOCK_SHARE * len(ids)
    return states


def current_level(states: list[LevelState]) -> LevelState | None:
    """The first open level that is not finished yet."""
    open_levels = [s for s in states if s.unlocked]
    for s in open_levels:
        if s.solved < s.total:
            return s
    return open_levels[-1] if open_levels else None


def next_exercise(db: Session, states: list[LevelState], today: date) -> tuple[Exercise | None, bool]:
    """What to do next: a due review first, then the first unsolved exercise. (exercise, is_review)"""
    reviews = due_reviews(db, today)
    if reviews:
        return reviews[0], True
    progress = progress_map(db)
    for s in states:
        if not s.unlocked:
            continue
        for topic in s.level.topics:
            for ex in topic.exercises:
                if not (progress.get(ex.id) and progress[ex.id].solved):
                    return ex, False
    return None, False


def _local_day(moment: datetime, tz: ZoneInfo) -> date:
    return moment.astimezone(tz).date()


def solved_today(db: Session, today: date, tz: ZoneInfo) -> int:
    """How many different exercises I passed today (new or review)."""
    since = datetime.combine(today, datetime.min.time(), tzinfo=tz)
    rows = db.scalars(select(Attempt.exercise_id).where(Attempt.passed, Attempt.created_at >= since))
    return len(set(rows))


def practice_days(db: Session, tz: ZoneInfo, since: date) -> set[date]:
    start = datetime.combine(since, datetime.min.time(), tzinfo=tz)
    rows = db.scalars(select(Attempt.created_at).where(Attempt.passed, Attempt.created_at >= start))
    return {_local_day(r, tz) for r in rows}


def streak(db: Session, tz: ZoneInfo, today: date) -> int:
    """Days in a row with at least one solved exercise, ending today (or yesterday)."""
    days = practice_days(db, tz, today - timedelta(days=400))
    d = today if today in days else today - timedelta(days=1)
    count = 0
    while d in days:
        count += 1
        d -= timedelta(days=1)
    return count
