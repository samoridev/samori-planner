"""The Today tab: days from the template, blocks, tasks, routines."""

from datetime import date, datetime, time

from sqlalchemy import select

from app import planner
from app.models import DONE, Block, Day, Routine, RoutineCheck, Task, TemplateBlock
from tests.conftest import HX

MONDAY = "2030-01-07"
SATURDAY = "2030-01-05"


def test_new_day_gets_the_four_default_blocks(auth, db):
    page = auth.get(f"/app/day/{MONDAY}")
    assert page.status_code == 200
    for title, *_ in planner.DEFAULT_TEMPLATE:
        assert title in page.text
    day = db.get(Day, date(2030, 1, 7))
    assert len(day.blocks) == 4
    assert sum(planner.planned_minutes(b) for b in day.blocks) == 10 * 60


def test_saturday_is_a_rest_day(auth, db):
    page = auth.get(f"/app/day/{SATURDAY}")
    assert "روز استراحت" in page.text
    assert db.get(Day, date(2030, 1, 5)).blocks == []


def test_rest_day_can_become_a_work_day(auth, db):
    auth.get(f"/app/day/{SATURDAY}")
    auth.post(f"/app/day/{SATURDAY}/rest", data={"rest": "0"})
    day = db.get(Day, date(2030, 1, 5))
    db.refresh(day)
    assert not day.is_rest and len(day.blocks) == 4


def test_past_day_is_not_created_by_looking_at_it(auth, db):
    page = auth.get("/app/day/2020-03-02")
    assert "برنامه‌ای ثبت نشده" in page.text
    assert db.get(Day, date(2020, 3, 2)) is None


def _first_block(db) -> Block:
    return db.scalars(select(Block).where(Block.day_date == date(2030, 1, 7)).order_by(Block.start_time)).first()


def test_block_start_and_finish_with_htmx(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    block = _first_block(db)
    res = auth.post(f"/app/blocks/{block.id}/act", data={"action": "start"}, headers=HX)
    assert res.status_code == 200
    assert f'id="block-{block.id}"' in res.text and "s-active" in res.text
    res = auth.post(f"/app/blocks/{block.id}/act", data={"action": "finish"}, headers=HX)
    assert "s-done" in res.text
    assert 'hx-swap-oob="true"' in res.text  # the progress ring updates too
    db.refresh(block)
    assert block.status == DONE and block.started_at and block.finished_at


def test_block_skip_and_reset(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    block = _first_block(db)
    auth.post(f"/app/blocks/{block.id}/act", data={"action": "skip"}, headers=HX)
    db.refresh(block)
    assert block.status == "skipped"
    assert planner.actual_minutes(block) == 0
    auth.post(f"/app/blocks/{block.id}/act", data={"action": "reset"}, headers=HX)
    db.refresh(block)
    assert block.status == "planned"


def test_done_without_timer_counts_planned_time(db):
    block = Block(title="x", kind="python", start_time=time(9), end_time=time(12), status=DONE)
    assert planner.actual_minutes(block) == 180


def test_edit_block_checks_the_times(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    block = _first_block(db)
    bad = auth.post(
        f"/app/blocks/{block.id}",
        data={"title": "Deep work", "kind": "python", "start": "12:00", "end": "10:00"},
        headers=HX,
    )
    assert "ساعت پایان باید بعد از ساعت شروع باشد" in bad.text
    ok = auth.post(
        f"/app/blocks/{block.id}",
        data={"title": "Deep work", "kind": "python", "start": "08:00", "end": "10:30"},
        headers=HX,
    )
    assert ok.status_code == 200
    db.refresh(block)
    assert block.title == "Deep work" and block.start_time == time(8)


def test_add_and_delete_block(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    auth.post(f"/app/day/{MONDAY}/blocks", data={"title": "ورزش", "kind": "other", "start": "07:00", "end": "07:45"})
    day = db.get(Day, date(2030, 1, 7))
    db.refresh(day)
    assert len(day.blocks) == 5 and day.blocks[0].title == "ورزش"
    auth.post(f"/app/blocks/{day.blocks[0].id}/delete", headers=HX)
    db.refresh(day)
    assert len(day.blocks) == 4


SAT_MON_WED = ["5", "0", "2"]


def _titles(db, d: date) -> list[str]:
    day = db.get(Day, d)
    db.refresh(day)
    return [b.title for b in day.blocks]


def test_add_block_that_repeats_on_chosen_weekdays(auth, db):
    # Monday and the next Tuesday are open already; Wednesday is not built yet.
    auth.get(f"/app/day/{MONDAY}")
    auth.get("/app/day/2030-01-08")
    auth.post(f"/app/day/{MONDAY}/blocks", data={"title": "ورزش", "kind": "health", "start": "20:00", "end": "20:30",
                                                  "repeat": "1", "days": SAT_MON_WED})
    tb = db.scalars(select(TemplateBlock).where(TemplateBlock.title == "ورزش")).one()
    assert planner.mask_days(tb.weekdays) == [0, 2, 5] and tb.kind == "health"
    assert _titles(db, date(2030, 1, 7)).count("ورزش") == 1  # the open Monday got it once
    assert "ورزش" not in _titles(db, date(2030, 1, 8))  # Tuesday is not a chosen day
    assert "ورزش" in auth.get("/app/day/2030-01-09").text  # Wednesday, built later
    # Saturday is the rest day: the workout still comes, the work blocks do not.
    sat = auth.get(f"/app/day/{SATURDAY}")
    assert "روز استراحت" in sat.text and "ورزش" in sat.text
    assert _titles(db, date(2030, 1, 5)) == ["ورزش"]


def test_repeat_without_days_adds_only_this_day(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    auth.post(f"/app/day/{MONDAY}/blocks", data={"title": "ورزش", "kind": "health", "start": "20:00", "end": "20:30",
                                                  "repeat": "1"})
    assert db.scalars(select(TemplateBlock).where(TemplateBlock.title == "ورزش")).first() is None
    assert "ورزش" in _titles(db, date(2030, 1, 7))


def test_repeating_work_block_skips_days_already_resting(db):
    sat = planner.ensure_day(db, date(2030, 1, 5))
    planner.add_template_block(db, "پروژه", "portfolio", time(8), time(9), planner.weekdays_mask([5, 0]),
                               from_date=date(2030, 1, 1))
    assert sat.is_rest and sat.blocks == []
    # A day from before `from_date` is left alone.
    planner.ensure_day(db, date(2029, 12, 31))
    planner.add_template_block(db, "ورزش", "health", time(7), time(8), 127, from_date=date(2030, 1, 1))
    assert "ورزش" not in [b.title for b in db.get(Day, date(2029, 12, 31)).blocks]
    assert [b.title for b in sat.blocks] == ["ورزش"]


def test_repeating_block_page_has_weekday_chips(auth):
    page = auth.get(f"/app/day/{MONDAY}")
    assert 'name="repeat"' in page.text and "روزهای تکرار" in page.text
    # The day being viewed (Monday = 0) is chosen by default.
    assert 'name="days" value="0" checked' in page.text


def test_tasks_add_toggle_star_move_delete(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    block = _first_block(db)
    res = auth.post(f"/app/day/{MONDAY}/tasks", data={"title": "حل دو تمرین", "block_id": str(block.id)}, headers=HX)
    assert f'id="tasks-{block.id}"' in res.text and "حل دو تمرین" in res.text
    task = db.scalars(select(Task)).one()
    assert task.block_id == block.id

    auth.post(f"/app/tasks/{task.id}/toggle", headers=HX)
    auth.post(f"/app/tasks/{task.id}/star", headers=HX)
    db.refresh(task)
    assert task.done and task.important

    auth.post(f"/app/tasks/{task.id}/toggle", headers=HX)
    auth.post(f"/app/tasks/{task.id}/tomorrow", headers=HX)
    db.refresh(task)
    assert task.day_date == date(2030, 1, 8)
    tomorrow_python = next(b for b in db.get(Day, date(2030, 1, 8)).blocks if b.kind == "python")
    assert task.block_id == tomorrow_python.id  # same kind of block on the next day

    auth.post(f"/app/tasks/{task.id}/delete", headers=HX)
    assert db.scalars(select(Task)).all() == []


def test_loose_task_without_block(auth, db):
    res = auth.post(f"/app/day/{MONDAY}/tasks", data={"title": "تماس با بانک", "block_id": ""}, headers=HX)
    assert 'id="tasks-loose"' in res.text
    assert db.scalars(select(Task)).one().block_id is None


def test_routine_check_toggles(auth, db):
    routine = db.scalars(select(Routine)).first()
    res = auth.post(f"/app/routines/{routine.id}/check", data={"d": MONDAY}, headers=HX)
    assert res.status_code == 200 and 'aria-pressed="true"' in res.text
    assert db.get(RoutineCheck, (routine.id, date(2030, 1, 7))) is not None
    auth.post(f"/app/routines/{routine.id}/check", data={"d": MONDAY}, headers=HX)
    assert db.get(RoutineCheck, (routine.id, date(2030, 1, 7))) is None


def test_routine_weekdays(db):
    r = Routine(title="x", time=time(8), weekdays=planner.weekdays_mask([0, 2]))
    assert r.runs_on(date(2030, 1, 7))  # Monday
    assert not r.runs_on(date(2030, 1, 8))  # Tuesday
    assert planner.mask_days(r.weekdays) == [0, 2]


def test_summary_finds_the_current_and_next_block(auth, db):
    auth.get(f"/app/day/{MONDAY}")
    day = db.get(Day, date(2030, 1, 7))
    at_ten = datetime(2030, 1, 7, 10, 0)
    s = planner.summarize(day, at_ten)
    assert s.current.kind == "python"
    assert s.upcoming.kind == "portfolio"
    assert s.total == 4 and s.percent == 0
