"""The Progress tab: a week, a month or a year at a glance, and weekly targets."""

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from app import config, practice, prefs, stats
from app.auth import require_page_login
from app.db import get_db
from app.web import back, is_htmx, not_found, render, today

router = APIRouter(dependencies=[Depends(require_page_login)])


def _context(db: Session, kind: str, offset: int) -> dict:
    t = today()
    tz = config.settings.timezone
    p = prefs.get_all(db)
    period = stats.make_period(kind, offset, t)
    s = stats.compute(db, period, t, tz, p["targets"])
    states = practice.level_states(db, p["start_level"], p["unlock_all"])
    return {
        "tab": "progress",
        "kind": kind,
        "offset": offset,
        "s": s,
        "period": period,
        "has_today": period.start <= t <= period.end,
        "streak": practice.streak(db, tz, t),
        "level": practice.current_level(states),
        "solved_total": sum(1 for x in practice.progress_map(db).values() if x.solved),
        "exercise_total": len(practice.catalog().exercises),
    }


@router.get("/app/progress")
def progress_page(request: Request, p: str = "week", o: int = 0, db: Session = Depends(get_db)):
    kind = p if p in stats.PERIODS else "week"
    offset = max(min(o, 0), -520)  # no future periods
    return render(request, "progress.html", _context(db, kind, offset))


@router.post("/app/counters/{key}")
def bump(request: Request, key: str, delta: int = Form(1), db: Session = Depends(get_db)):
    if key not in stats.COUNTER_KEYS:
        raise not_found()
    stats.bump_counter(db, key, today(), 1 if delta > 0 else -1)
    if not is_htmx(request):
        return back("/app/progress")
    ctx = _context(db, "week", 0)
    row = next(r for r in ctx["s"].targets if r.key == key)
    return render(request, "partials/target_row.html", {**ctx, "row": row})
