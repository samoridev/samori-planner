"""The Practice tab: levels, lessons and exercises."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import ai, clock, practice, prefs
from app.auth import require_api_login, require_page_login
from app.db import get_db
from app.web import exercise_or_404, not_found, render, today

router = APIRouter()
page_login = [Depends(require_page_login)]


def _states(db: Session):
    p = prefs.get_all(db)
    return p, practice.level_states(db, p["start_level"], p["unlock_all"])


def _topic_open(states, topic: practice.Topic) -> bool:
    return any(s.level.n == topic.level and s.unlocked for s in states)


@router.get("/app/practice", dependencies=page_login)
def overview(request: Request, db: Session = Depends(get_db)):
    p, states = _states(db)
    t = today()
    tz = clock.tz()
    next_ex, is_review = practice.next_exercise(db, states, t)
    progress = practice.progress_map(db)
    return render(
        request,
        "practice.html",
        {
            "tab": "practice",
            "states": states,
            "current": practice.current_level(states),
            "progress": progress,
            "next": next_ex,
            "is_review": is_review,
            "reviews": practice.due_reviews(db, t),
            "done_today": practice.solved_today(db, t, tz),
            "goal": p["practice_goal"],
            "streak": practice.streak(db, tz, t),
            "topics": practice.catalog().topics,
        },
    )


@router.get("/app/practice/topic/{topic_id}", dependencies=page_login)
def topic_page(request: Request, topic_id: str, db: Session = Depends(get_db)):
    topic = practice.catalog().topics.get(topic_id)
    if topic is None:
        raise not_found()
    _, states = _states(db)
    level = next(s for s in states if s.level.n == topic.level)
    return render(
        request,
        "topic.html",
        {
            "tab": "practice",
            "topic": topic,
            "level": level,
            "locked": not _topic_open(states, topic),
            "progress": practice.progress_map(db),
        },
    )


def _neighbours(ex: practice.Exercise):
    """The next exercise in the same topic, or the first one of the next topic."""
    cat = practice.catalog()
    flat = [e for lv in cat.levels for t in lv.topics for e in t.exercises]
    i = flat.index(ex)
    return flat[i + 1] if i + 1 < len(flat) else None


@router.get("/app/practice/x/{exercise_id}", dependencies=page_login)
def exercise_page(request: Request, exercise_id: str, db: Session = Depends(get_db)):
    ex = exercise_or_404(exercise_id)
    p, states = _states(db)
    topic = practice.catalog().topics[ex.topic_id]
    prog = practice.progress_map(db).get(ex.id)
    index = topic.exercises.index(ex)
    is_review = bool(prog and prog.due and prog.due <= today())
    # A review is from memory: the editor starts empty again, not with the old answer in it.
    start_code = prog.last_code if prog and prog.last_code and not is_review else ex.starter
    return render(
        request,
        "exercise.html",
        {
            "tab": "practice",
            "ex": ex,
            "topic": topic,
            "index": index,
            "prog": prog,
            "locked": not _topic_open(states, topic),
            "next": _neighbours(ex),
            "is_review": is_review,
            "start_code": start_code,
            "ai_ready": ai.ready(p) and ex.kind == "code",
            "ex_data": {
                "id": ex.id,
                "kind": ex.kind,
                "answer": ex.answer,
                "lines": ex.lines,
                "distractors": ex.distractors,
                "setup": ex.setup,
                "starter": ex.starter,
                "solution": ex.solution if ex.kind == "code" else "\n".join(ex.lines),
                "checks": [{"label": c.label, "expr": c.expr} for c in ex.checks],
                "hints": ex.hints,
            },
        },
    )


class AttemptIn(BaseModel):
    passed: bool
    code: str = Field(default="", max_length=20000)


@router.post("/app/practice/x/{exercise_id}/attempt", dependencies=[Depends(require_api_login)])
def attempt(exercise_id: str, body: AttemptIn, db: Session = Depends(get_db)):
    exercise_or_404(exercise_id)
    t = today()
    prog = practice.record_attempt(db, exercise_id, body.passed, body.code, t)
    p = prefs.get_all(db)
    return {
        "solved": prog.solved,
        "review_due": prog.due.isoformat() if prog.due else None,
        "done_today": practice.solved_today(db, t, clock.tz()),
        "goal": p["practice_goal"],
    }


class CheckIn(BaseModel):
    label: str = Field(max_length=200)
    passed: bool


class FeedbackIn(BaseModel):
    code: str = Field(max_length=20000)
    checks: list[CheckIn] = Field(default_factory=list, max_length=20)
    output: str = Field(default="", max_length=4000)
    error: str = Field(default="", max_length=4000)


@router.post("/app/practice/x/{exercise_id}/feedback", dependencies=[Depends(require_api_login)])
async def feedback(request: Request, exercise_id: str, body: FeedbackIn, db: Session = Depends(get_db)):
    """AI feedback on my last check of a code exercise, as an HTML card."""
    ex = exercise_or_404(exercise_id)
    if ex.kind != "code":
        raise not_found()
    # The labels come from the exercise file, not from the page.
    labels = [c.label for c in ex.checks]
    checks = [(labels[i], c.passed) for i, c in enumerate(body.checks[: len(labels)])]
    p = prefs.get_all(db)
    try:
        view = await run_in_threadpool(ai.feedback, db, p, ex, body.code, checks, body.output, body.error)
    except ai.AIError as exc:
        return render(request, "partials/ai_feedback.html", {"error": str(exc)})
    return render(request, "partials/ai_feedback.html", {"fb": view})
