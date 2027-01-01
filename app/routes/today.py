"""The Today tab: the day's blocks, tasks and routines."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import agenda, clock, dates, planner, practice, prefs
from app.auth import require_page_login
from app.db import get_db
from app.models import DONE, SKIPPED, Block, Day, Routine, Task
from app.web import back, day_url, is_htmx, not_found, now_local, parse_day, render, today

router = APIRouter(dependencies=[Depends(require_page_login)])


def _week(db: Session, d: date) -> list[dict]:
    days = dates.week_days(d)
    stored = {
        x.date: x
        for x in db.scalars(
            select(Day).where(Day.date >= days[0], Day.date <= days[-1]).options(selectinload(Day.blocks))
        )
    }
    t = today()
    out = []
    for x in days:
        day = stored.get(x)
        state = ""
        if day is not None:
            if day.is_rest:
                state = "rest"
            elif day.blocks:
                counted = [b for b in day.blocks if b.status != SKIPPED]  # the same count as the ring
                done = sum(b.status == DONE for b in counted)
                state = "full" if counted and done == len(counted) else ("part" if done else "")
        out.append({
            "date": x,
            "letter": dates.WEEKDAY_LETTERS[x.weekday()],
            "num": clock.day_number(x),
            "url": day_url(x),
            "selected": x == d,
            "today": x == t,
            "state": state,
        })
    return out


def _tasks_by_block(day: Day | None) -> dict:
    groups: dict = {}
    if day is None:
        return groups
    block_ids = {b.id for b in day.blocks}
    for task in day.tasks:
        key = task.block_id if task.block_id in block_ids else None
        groups.setdefault(key, []).append(task)
    return groups


def _common(db: Session, day: Day | None, d: date) -> dict:
    now = now_local()
    return {
        "day": day,
        "d": d,
        "is_today": d == now.date(),
        "is_past": d < now.date(),
        "now": now,
        "summary": planner.summarize(day, now) if day else None,
        "blocks": planner.shown_blocks(day) if day else [],
        "groups": _tasks_by_block(day),
        "url": day_url(d),
    }


def day_page(request: Request, db: Session, d: date, add: dict | None = None, status_code: int = 200):
    """One day. `add` is a new block that could not be saved: what was typed, and why."""
    t = today()
    day = planner.ensure_day(db, d) if d >= t else planner.get_day(db, d)
    p = prefs.get_all(db)
    ctx = _common(db, day, d)
    states = practice.level_states(db, p["start_level"], p["unlock_all"])
    next_ex, is_review = practice.next_exercise(db, states, t)
    ctx.update(
        greeting=dates.greeting(ctx["now"]),
        date_main=clock.label(d),
        date_other=clock.other_label(d),
        relative=dates.relative_day(d, t),
        week=_week(db, d),
        prev_week=day_url(d - timedelta(days=7)),
        next_week=day_url(d + timedelta(days=7)),
        routines=planner.routines_for(db, d),
        events=agenda.for_day(db, d),
        left_over=planner.left_over(db, t) if d == t else [],
        add=add or {},
        kinds=planner.KIND_LABELS,
        practice={
            "next": next_ex,
            "is_review": is_review,
            "reviews": len(practice.due_reviews(db, t)),
            "done": practice.solved_today(db, t, clock.tz()),
            "goal": p["practice_goal"],
            "streak": practice.streak(db, clock.tz(), t),
        },
        tab="today",
    )
    return render(request, "today.html", ctx, status_code)


@router.get("/app/")
def today_page(request: Request, db: Session = Depends(get_db)):
    return day_page(request, db, today())


@router.get("/app/day/{value}")
def other_day(request: Request, value: str, db: Session = Depends(get_db)):
    d = parse_day(value)
    if d == today():
        return back("/app/")
    return day_page(request, db, d)


@router.post("/app/day/{value}/create")
def create_day(value: str, db: Session = Depends(get_db)):
    d = parse_day(value)
    planner.ensure_day(db, d)
    return back(day_url(d))


@router.post("/app/day/{value}/rest")
def toggle_rest(value: str, rest: str = Form("1"), db: Session = Depends(get_db)):
    d = parse_day(value)
    planner.set_rest(db, planner.ensure_day(db, d), rest == "1")
    return back(day_url(d))


@router.post("/app/day/{value}/blocks")
def add_block(
    request: Request,
    value: str,
    title: str = Form(...),
    kind: str = Form("other"),
    start: str = Form(...),
    end: str = Form(...),
    repeat: str = Form(""),
    days: list[int] = Form([]),
    db: Session = Depends(get_db),
):
    """Add a block to this day, or with "repeat" on, to every week on the chosen weekdays."""
    d = parse_day(value)
    day = planner.ensure_day(db, d)
    mask = planner.weekdays_mask(days) if repeat else 0
    try:
        start_t, end_t = dates.parse_hhmm(start), dates.parse_hhmm(end)
        if mask:
            planner.add_template_block(db, title, kind, start_t, end_t, mask, from_date=today(), also=day)
        else:
            planner.add_block(db, day, title, kind, start_t, end_t)
    except ValueError as exc:  # a PlannerError carries a message to show; a broken time does not
        error = str(exc) if isinstance(exc, planner.PlannerError) else "ساعت نامعتبر است."
        add = {"title": title, "kind": kind, "start": start, "end": end, "repeat": repeat, "days": days}
        return day_page(request, db, d, add={**add, "error": error}, status_code=422)
    return back(day_url(d))


# ---------- Blocks (HTMX: answer with the block card and the updated summary) ----------


def _block_or_404(db: Session, block_id: int) -> Block:
    block = db.get(Block, block_id)
    if block is None:
        raise not_found()
    return block


def _block_response(request: Request, db: Session, block: Block | None, day: Day, edit: bool = False, error: str = ""):
    if not is_htmx(request):
        return back(day_url(day.date))
    db.refresh(day)
    ctx = _common(db, day, day.date)
    ctx.update(block=block, edit=edit, error=error, kinds=planner.KIND_LABELS, oob=True)
    return render(request, "partials/block_response.html", ctx)


@router.get("/app/blocks/{block_id}")
def block_card(request: Request, block_id: int, db: Session = Depends(get_db)):
    block = _block_or_404(db, block_id)
    return _block_response(request, db, block, block.day)


@router.get("/app/blocks/{block_id}/edit")
def block_edit(request: Request, block_id: int, db: Session = Depends(get_db)):
    block = _block_or_404(db, block_id)
    return _block_response(request, db, block, block.day, edit=True)


@router.post("/app/blocks/{block_id}/act")
def block_act(request: Request, block_id: int, action: str = Form(...), db: Session = Depends(get_db)):
    block = _block_or_404(db, block_id)
    try:
        planner.block_action(db, block, action)
    except planner.PlannerError:
        pass
    return _block_response(request, db, block, block.day)


@router.post("/app/blocks/{block_id}")
def block_save(
    request: Request,
    block_id: int,
    title: str = Form(...),
    kind: str = Form("other"),
    start: str = Form(...),
    end: str = Form(...),
    db: Session = Depends(get_db),
):
    block = _block_or_404(db, block_id)
    try:
        planner.update_block(db, block, title, kind, dates.parse_hhmm(start), dates.parse_hhmm(end))
    except planner.PlannerError as exc:
        return _block_response(request, db, block, block.day, edit=True, error=str(exc))
    except ValueError:
        return _block_response(request, db, block, block.day, edit=True, error="ساعت نامعتبر است.")
    return _block_response(request, db, block, block.day)


@router.post("/app/blocks/{block_id}/delete")
def block_delete(request: Request, block_id: int, db: Session = Depends(get_db)):
    block = _block_or_404(db, block_id)
    day = block.day
    day.blocks.remove(block)
    db.commit()
    return _block_response(request, db, None, day)


# ---------- Tasks (HTMX: answer with the task group and the summary) ----------


def _task_or_404(db: Session, task_id: int) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise not_found()
    return task


def _tasks_response(request: Request, db: Session, day: Day, group: int | None):
    if not is_htmx(request):
        return back(day_url(day.date))
    db.refresh(day)
    ctx = _common(db, day, day.date)
    ctx.update(group=group, tasks=ctx["groups"].get(group, []), oob=True)
    return render(request, "partials/tasks_response.html", ctx)


def _group_of(task: Task) -> int | None:
    block_ids = {b.id for b in task.day.blocks}
    return task.block_id if task.block_id in block_ids else None


@router.post("/app/day/{value}/tasks")
def task_add(
    request: Request,
    value: str,
    title: str = Form(...),
    block_id: str = Form(""),
    db: Session = Depends(get_db),
):
    d = parse_day(value)
    day = planner.ensure_day(db, d)
    group = int(block_id) if block_id.isdigit() else None
    try:
        task = planner.add_task(db, day, title, group)
        group = task.block_id
    except planner.PlannerError:
        pass
    return _tasks_response(request, db, day, group)


@router.post("/app/tasks/{task_id}/{action}")
def task_act(request: Request, task_id: int, action: str, where: str = Form(""), db: Session = Depends(get_db)):
    task = _task_or_404(db, task_id)
    day, group = task.day, _group_of(task)
    if action == "toggle":
        planner.toggle_task(db, task)
    elif action == "star":
        planner.star_task(db, task)
    elif action == "delete":
        day.tasks.remove(task)
        db.commit()
    elif action == "tomorrow":
        planner.move_task_to_next_day(db, task)
    else:
        raise not_found()
    if where == "today":  # from the card with tasks left over from earlier days
        return back("/app/")
    return _tasks_response(request, db, day, group)


# ---------- Routines ----------


@router.post("/app/routines/{routine_id}/check")
def routine_check(request: Request, routine_id: int, d: str = Form(...), db: Session = Depends(get_db)):
    routine = db.get(Routine, routine_id)
    if routine is None:
        raise not_found()
    day = parse_day(d)
    planner.toggle_routine(db, routine, day)
    if not is_htmx(request):
        return back(day_url(day))
    return render(
        request,
        "partials/routines.html",
        {"routines": planner.routines_for(db, day), "d": day, "is_past": day < today()},
    )
