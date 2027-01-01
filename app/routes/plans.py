"""Plans: one-off things with a date (and usually a time), for tomorrow and later."""

from datetime import timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import agenda, clock, prefs
from app.auth import require_page_login
from app.db import get_db
from app.models import Event
from app.planner import PlannerError
from app.web import back, day_url, is_htmx, not_found, parse_day, render, today

router = APIRouter(dependencies=[Depends(require_page_login)])
PAST_SHOWN = 14  # days of past plans under "earlier"


def _context(db: Session, form: dict | None = None, error: str = "", note: str = "", focus_date=None,
             edit: dict | None = None) -> dict:
    t = today()
    p = prefs.get_all(db)
    form = form or {}
    selected = focus_date or t + timedelta(days=1)
    return {
        "tab": "notebook",
        "section": "plans",
        "t": t,
        "groups": agenda.agenda(db, t, t + timedelta(days=agenda.FUTURE_DAYS), t),
        "past": list(reversed(agenda.between(db, t - timedelta(days=PAST_SHOWN), t - timedelta(days=1)))),
        "date_options": agenda.date_options(t, selected),
        "remind_choices": agenda.REMIND_CHOICES,
        "form": {
            "title": form.get("title", ""),
            "date": form.get("date", selected.isoformat()),
            "time": form.get("time", ""),
            "end": form.get("end", ""),
            "remind": form.get("remind", str(p["plan_remind_min"])),
            "note": form.get("note", ""),
        },
        "error": error,
        "edit": edit,  # a plan whose change had a mistake: what was typed, and why it was not saved
        "note": note,
        "day_options": lambda d: agenda.date_options(t, d),
    }


def _answer(request: Request, db: Session, **kwargs) -> Response:
    if not is_htmx(request):
        return back("/app/plans")
    return render(request, "partials/plans_body.html", _context(db, **kwargs))


@router.get("/app/plans")
def plans_page(request: Request, d: str = "", db: Session = Depends(get_db)):
    focus = parse_day(d) if d else None
    if focus is not None and focus < today():
        focus = None
    return render(request, "plans.html", _context(db, focus_date=focus))


@router.post("/app/plans")
async def add_plan(request: Request, db: Session = Depends(get_db)):
    form = {k: str(v) for k, v in (await request.form()).items()}
    t = today()
    try:
        if form.get("time", "").strip():
            event = agenda.add(db, t, d=form.get("date", ""), at=form["time"], end=form.get("end"),
                               title=form.get("title", ""), note=form.get("note", ""), remind=form.get("remind"))
            note = f"اضافه شد: {agenda.day_relative(event.date, t)}."
        else:
            d = agenda.clean_date(form.get("date", ""), t, past=0)
            agenda.add_task(db, d, form.get("title", ""))
            note = f"به کارهای {agenda.day_relative(d, t)} اضافه شد."
    except PlannerError as exc:
        db.rollback()
        return _answer(request, db, form=form, error=str(exc))
    return _answer(request, db, note=note)


def _event_or_404(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if event is None:
        raise not_found()
    return event


@router.post("/app/plans/{event_id}")
async def save_plan(request: Request, event_id: int, db: Session = Depends(get_db)):
    event = _event_or_404(db, event_id)
    form = await request.form()
    if form.get("delete"):
        db.delete(event)
        db.commit()
        return _answer(request, db, note="حذف شد.")
    try:
        agenda.update(
            db, event, today(), d=form.get("date", ""), at=form.get("time", ""), end=form.get("end"),
            title=form.get("title", ""), note=form.get("note", ""), remind=form.get("remind"),
        )
    except PlannerError as exc:
        db.rollback()
        typed = {k: str(form.get(k) or "") for k in ("title", "date", "time", "end", "remind", "note")}
        return _answer(request, db, edit={"id": event_id, "error": str(exc), **typed})
    return _answer(request, db, note="ذخیره شد.")


@router.post("/app/plans/{event_id}/done")
def toggle_plan(request: Request, event_id: int, where: str = Form(""), db: Session = Depends(get_db)):
    event = _event_or_404(db, event_id)
    agenda.toggle_done(db, event)
    if where == "day":  # from a day page: answer with that day's plans card
        if not is_htmx(request):
            return back(day_url(event.date))
        return render(request, "partials/agenda_card.html", {"events": agenda.for_day(db, event.date), "d": event.date})
    return _answer(request, db)


@router.get("/app/plans/{event_id}.ics")
def plan_ics(event_id: int, db: Session = Depends(get_db)):
    event = _event_or_404(db, event_id)
    body = agenda.ics(event, clock.tz())
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'inline; filename="plan-{event.id}.ics"'},
    )
