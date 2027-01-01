"""The weekly review (Sunday): the week's numbers, my own notes, and an optional AI summary."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import ai, clock, journal, prefs, stats, telegram
from app.auth import require_page_login
from app.dates import week_start
from app.db import get_db
from app.models import AICall, WeekReview
from app.web import back, is_htmx, render, today

router = APIRouter(dependencies=[Depends(require_page_login)])
NOTE_FIELDS = ("went_well", "hard", "next_focus")
NOTE_LIMIT = 2000


def _offset(o: int) -> int:
    return max(min(o, 0), -520)  # no future weeks


def _default_offset() -> int:
    """The week starts on Saturday and the review is on Sunday: then the week to look back on is the last one."""
    t = today()
    return -1 if (t - week_start(t)).days <= 1 else 0


def _week(db: Session, o: int) -> tuple[stats.Period, stats.Stats, dict]:
    t = today()
    p = prefs.get_all(db)
    period = stats.make_period("week", o, t)
    return period, stats.compute(db, period, t, clock.tz(), p["targets"]), p


def _review(db: Session, period: stats.Period) -> WeekReview | None:
    return db.get(WeekReview, period.start)


def _summary(db: Session, review: WeekReview | None) -> ai.WeeklyView | None:
    if review is None or review.summary_call_id is None:
        return None
    call = db.get(AICall, review.summary_call_id)
    return ai.weekly_view(call, cached=False) if call is not None and call.ok else None


def _context(db: Session, o: int, **extra) -> dict:
    period, s, p = _week(db, o)
    review = _review(db, period)
    ctx = {
        "tab": "progress",
        "offset": o,
        "period": period,
        "s": s,
        "review": review,
        "summary": _summary(db, review),
        "ai_ready": ai.ready(p),
        "telegram_ready": prefs.telegram_ready(p),
    }
    ctx.update(extra)
    return ctx


def facts(period: stats.Period, s: stats.Stats, review: WeekReview | None, journal_facts: dict | None = None) -> dict:
    """The week as plain numbers for the model. Keys are English, my notes are Persian."""

    def hours(minutes: int) -> float:
        return round(minutes / 60, 1)

    return {
        "week": f"{period.start.isoformat()} to {period.end.isoformat()} (Saturday to Friday)",
        "hours": {"planned": hours(s.planned_min), "actual": hours(s.actual_min), "coding": hours(s.coding_min)},
        "hours_by_kind": {k.kind: {"planned": hours(k.planned), "actual": hours(k.actual)} for k in s.kinds},
        "blocks": {"done": s.blocks_done, "planned": s.blocks_total},
        "tasks": {"done": s.tasks_done, "total": s.tasks_total},
        "routines": {"done": s.routines_done, "due": s.routines_expected},
        "python_practice": {
            "attempts": s.attempts,
            "passed_attempts": s.passed,
            "new_exercises_solved": s.solved_new,
            "days_practiced": s.practice_days,
        },
        "weekly_targets": {t.key: {"done": round(t.value, 1), "target": t.target} for t in s.targets},
        "my_notes": {f: (getattr(review, f) if review else "") for f in NOTE_FIELDS},
        # Only counts and the mood average: the journal's words stay out of the prompt.
        "journal": journal_facts or {"entries": 0, "average_mood_1_to_5": None},
    }


@router.get("/app/review")
def review_page(request: Request, o: int | None = None, db: Session = Depends(get_db)):
    return render(request, "review.html", _context(db, _offset(_default_offset() if o is None else o)))


@router.post("/app/review/notes")
async def save_notes(request: Request, o: int = 0, db: Session = Depends(get_db)):
    o = _offset(o)
    form = await request.form()
    period, _, _ = _week(db, o)
    review = _review(db, period)
    if review is None:
        review = WeekReview(week_start=period.start)
        db.add(review)
    for field in NOTE_FIELDS:
        setattr(review, field, (form.get(field) or "").strip()[:NOTE_LIMIT])
    db.commit()
    if not is_htmx(request):
        return back(f"/app/review?o={o}")
    return render(request, "partials/review_notes.html", _context(db, o, note="یادداشت‌ها ذخیره شد."))


@router.post("/app/review/summary")
async def make_summary(request: Request, o: int = 0, db: Session = Depends(get_db)):
    o = _offset(o)
    period, s, p = _week(db, o)
    review = _review(db, period)
    try:
        week_facts = facts(period, s, review, journal.week_facts(db, period.start, period.end))
        call, _ = await run_in_threadpool(ai.weekly_summary, db, p, period.start, week_facts)
    except ai.AIError as exc:
        if not is_htmx(request):
            return back(f"/app/review?o={o}")
        return render(request, "partials/review_summary.html", _context(db, o, error=str(exc)))
    if review is None:
        review = WeekReview(week_start=period.start)
        db.add(review)
    review.summary_call_id = call.id
    db.commit()
    if not is_htmx(request):
        return back(f"/app/review?o={o}")
    return render(request, "partials/review_summary.html", _context(db, o))


@router.post("/app/review/telegram")
async def send_summary(request: Request, o: int = 0, db: Session = Depends(get_db)):
    o = _offset(o)
    ctx = _context(db, o)
    p = prefs.get_all(db)
    summary = ctx["summary"]
    note, error = "", ""
    if summary is None or not prefs.telegram_ready(p):
        error = "اول جمع‌بندی را بساز و تلگرام را در تنظیمات وصل کن."
    else:
        period = ctx["period"]
        dates = period.subtitles[0] if len(period.subtitles) > 1 else period.title
        title = f"مرور هفتگی، {dates}"
        try:
            await run_in_threadpool(
                telegram.send_message, p["telegram_token"], p["telegram_chat"], ai.weekly_text(summary, title)
            )
            note = "به تلگرام فرستاده شد."
        except telegram.TelegramError:
            error = "تلگرام جواب نداد. کمی بعد دوباره امتحان کن."
    if not is_htmx(request):
        return back(f"/app/review?o={o}")
    ctx.update(note=note, error=error)
    return render(request, "partials/review_summary.html", ctx)
