"""The journal page: write or speak a note about the day."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app import ai, journal, prefs
from app.auth import require_page_login
from app.db import get_db
from app.models import JournalEntry
from app.planner import PlannerError
from app.web import back, not_found, render, today

router = APIRouter(dependencies=[Depends(require_page_login)])


@router.get("/app/journal")
def journal_page(request: Request, page: int = 0, saved: int = 0, error: str = "", empty: int = 0, db: Session = Depends(get_db)):
    t = today()
    entries, more = journal.page(db, page)
    return render(
        request,
        "journal.html",
        {
            "tab": "notebook",
            "section": "journal",
            "t": t,
            "entries": entries,
            "page": max(page, 0),
            "more": more,
            "saved": saved,
            "error": "متن یادداشت خالی است." if error else "",
            "empty": empty,  # the entry whose text was emptied while editing it
            "moods": journal.MOODS,
            "date_options": journal.date_options(t),
            "entry_dates": lambda d: journal.date_options(t, d),
            "voice_ready": ai.ready(prefs.get_all(db)),
        },
    )


@router.post("/app/journal")
async def add_entry(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        journal.add(db, today(), form.get("text", ""), d=form.get("date"), mood=form.get("mood"))
    except PlannerError:
        return back("/app/journal?error=1")
    return back("/app/journal?saved=1")


@router.post("/app/journal/{entry_id}")
async def save_entry(request: Request, entry_id: int, db: Session = Depends(get_db)):
    entry = db.get(JournalEntry, entry_id)
    if entry is None:
        raise not_found()
    form = await request.form()
    number = str(form.get("page") or "0")
    page = int(number) if number.isdigit() else 0
    if form.get("delete"):
        db.delete(entry)
        db.commit()
        return back(f"/app/journal?page={page}")
    try:
        journal.update(db, entry, today(), form.get("text", ""), d=form.get("date"), mood=form.get("mood"))
    except PlannerError:
        db.rollback()
        return back(f"/app/journal?page={page}&empty={entry_id}#entry-{entry_id}")
    return back(f"/app/journal?page={page}#entry-{entry_id}")
