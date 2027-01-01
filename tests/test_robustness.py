"""Faults found in the review of 2027-01-01. Each test failed before its fix."""

from datetime import date, datetime, time, timedelta

import pytest
import requests
from sqlalchemy import select

from app import agenda, backup, clock, planner, prefs, push, scheduler, stats
from app.db import utcnow
from app.models import ACTIVE, DONE, Block, Counter, Event, JobRun, JournalEntry, PushSubscription, Routine, Task
from tests.conftest import HX

MONDAY = date(2030, 1, 7)
SUNDAY = date(2030, 1, 13)


def at(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=clock.tz())


# ---------- Mistakes in a form say so, and nothing typed is lost ----------


def test_a_block_that_ends_before_it_starts_says_why(auth, db):
    d = MONDAY.isoformat()
    res = auth.post(
        f"/app/day/{d}/blocks", data={"title": "خواندن مقاله", "kind": "other", "start": "18:00", "end": "17:00"}
    )
    assert "ساعت پایان باید بعد از ساعت شروع باشد." in res.text
    assert 'value="خواندن مقاله"' in res.text and 'value="18:00"' in res.text
    assert db.scalar(select(Block).where(Block.title == "خواندن مقاله")) is None


def test_a_mistake_while_editing_a_plan_keeps_what_was_typed(auth, db):
    t = clock.today()
    e = agenda.add(db, t, d=t + timedelta(days=1), at="10:00", title="دکتر")
    form = {"title": "دکتر پوست", "date": e.date.isoformat(), "time": "12:00", "end": "11:00", "remind": "30",
            "note": "مدارک را ببر"}
    res = auth.post(f"/app/plans/{e.id}", data=form, headers=HX)
    assert "ساعت پایان باید بعد از ساعت شروع باشد." in res.text
    assert 'value="دکتر پوست"' in res.text and "مدارک را ببر" in res.text
    db.refresh(e)
    assert e.title == "دکتر"


def test_an_emptied_journal_note_is_reported(auth, db):
    auth.post("/app/journal", data={"text": "روز خوبی بود", "date": clock.today().isoformat()})
    entry = db.scalars(select(JournalEntry)).one()
    res = auth.post(f"/app/journal/{entry.id}", data={"text": "   ", "date": entry.date.isoformat()})
    assert "متن یادداشت خالی است." in res.text
    db.refresh(entry)
    assert entry.text == "روز خوبی بود"


# ---------- Reminders survive a bad connection ----------


def _two_phones(db):
    for n in (1, 2):
        db.add(PushSubscription(endpoint=f"https://push.example/{n}", p256dh="p", auth="a"))
    db.commit()


def test_a_network_error_on_one_phone_does_not_stop_the_other(db, settings, monkeypatch):
    from dataclasses import replace

    import app.config

    monkeypatch.setattr(app.config, "settings", replace(settings, vapid_private_key="key"))
    _two_phones(db)

    def flaky(subscription_info, **kwargs):
        if subscription_info["endpoint"].endswith("/1"):
            raise requests.ConnectionError("no route")

    monkeypatch.setattr(push, "webpush", flaky)
    assert push.send_to_all(db, "سلام", "متن") == 1


def test_one_failed_reminder_does_not_lose_the_next(db, settings, monkeypatch):
    prefs.set_many(db, {"morning_on": False, "evening_on": False, "backup_on": False, "remind_blocks": False})
    db.query(Routine).delete()
    db.add_all([Routine(title="اول", time=time(9, 0)), Routine(title="دوم", time=time(9, 0))])
    db.commit()
    sent = []

    def deliver(db, title, body, path="/app/"):
        if title == "اول":
            raise RuntimeError("boom")
        sent.append(title)

    monkeypatch.setattr(scheduler, "deliver", deliver)
    scheduler.run_once(at(MONDAY, 9, 1))
    assert sent == ["دوم"]


# ---------- Honest numbers ----------


def test_a_block_left_running_is_closed_the_next_day(db, settings):
    prefs.set_many(db, {"backup_on": False})
    day = planner.ensure_day(db, MONDAY)
    block = day.blocks[0]  # 9:00 to 12:00
    block.status, block.started_at = ACTIVE, at(MONDAY, 9, 30)
    late = day.blocks[3]  # 19:00 to 21:00, started after its own end
    late.status, late.started_at = ACTIVE, at(MONDAY, 22, 0)
    db.commit()

    scheduler.run_once(at(MONDAY, 23, 50))
    db.refresh(block)
    assert block.status == ACTIVE  # still the same day: maybe I am working late

    scheduler.run_once(at(MONDAY + timedelta(days=1), 0, 1))
    db.refresh(block), db.refresh(late)
    assert block.status == DONE and planner.actual_minutes(block) == 150  # up to the planned end
    assert late.status == DONE and planner.actual_minutes(late) == 120  # the planned length


def test_work_hidden_by_a_rest_day_does_not_count_as_missed(db, settings):
    day = planner.ensure_day(db, MONDAY)
    planner.set_rest(db, day, True)
    period = stats.make_period("week", 0, MONDAY)
    s = stats.compute(db, period, MONDAY, clock.tz(), {})
    assert s.blocks_total == 0 and s.planned_min == 0


def test_blocks_done_ahead_of_time_never_pass_one_hundred_percent(db, settings):
    planner.ensure_day(db, MONDAY)
    tomorrow = planner.ensure_day(db, MONDAY + timedelta(days=1))
    for block in [*planner.get_day(db, MONDAY).blocks, *tomorrow.blocks]:
        planner.block_action(db, block, "done")
    period = stats.make_period("week", 0, MONDAY)
    assert stats.compute(db, period, MONDAY, clock.tz(), {}).blocks_percent == 100


def test_minus_corrects_a_count_from_earlier_this_week(auth, db):
    t = clock.today()
    start = stats.week_start(t)
    if t == start:
        pytest.skip("the week starts today: there is no earlier day in it")
    db.add(Counter(date=start, key="applications", value=3))
    db.commit()
    auth.post("/app/counters/applications", data={"delta": "-1"}, headers=HX)
    db.expire_all()
    assert sum(c.value for c in db.scalars(select(Counter))) == 2


def test_the_sunday_review_opens_the_week_that_ended(auth, monkeypatch):
    """The week is Saturday to Friday, so on Sunday "this week" is one day old."""
    from app.routes import review

    monkeypatch.setattr(review, "today", lambda: SUNDAY)
    page = auth.get("/app/review").text
    assert "هفته‌ی پیش" in page
    assert "این هفته" in auth.get("/app/review?o=0").text
    monkeypatch.setattr(review, "today", lambda: SUNDAY + timedelta(days=3))
    assert "هفته‌ی پیش" not in auth.get("/app/review").text


# ---------- Plans, tasks, backups, login ----------


def test_moving_a_plan_keeps_its_length(db):
    e = agenda.add(db, MONDAY, d=MONDAY, at="10:00", end="11:30", title="جلسه")
    agenda.update(db, e, MONDAY, at="17:00")  # "move it to five": the assistant sends only the new time
    assert (e.time, e.end_time) == (time(17, 0), time(18, 30))
    agenda.update(db, e, MONDAY, at="23:00")  # would end after midnight
    assert (e.time, e.end_time) == (time(23, 0), None)


def test_an_old_task_moves_to_today_not_to_another_past_day(auth, db):
    t = clock.today()
    old = planner.ensure_day(db, t - timedelta(days=4))
    task = planner.add_task(db, old, "نامه را بفرست", None)
    auth.post(f"/app/tasks/{task.id}/tomorrow", headers=HX)
    db.refresh(task)
    assert task.day_date == t


def test_the_restore_command_from_the_guide_exists(db, settings, tmp_path, monkeypatch):
    from scripts import restore_backup

    planner.add_task(db, planner.ensure_day(db, MONDAY), "یادت نرود", None)
    name, content = backup.make_backup(db)
    path = tmp_path / name
    path.write_bytes(content)
    for task in db.scalars(select(Task)):
        db.delete(task)
    db.commit()
    assert restore_backup.main([str(path), "--yes"]) == 0
    db.expire_all()
    assert [x.title for x in db.scalars(select(Task))] == ["یادت نرود"]


def test_password_guessing_is_stopped(client, monkeypatch):
    from app.routes import system

    async def no_wait(_):
        return None

    monkeypatch.setattr(system.asyncio, "sleep", no_wait)
    codes = [client.post("/app/login", data={"password": "no"}).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5 and codes[5:] == [429] * 2


def test_old_job_records_are_cleared(db, settings):
    db.add(JobRun(key="evening:old", ran_at=utcnow() - timedelta(days=120)))
    db.commit()
    scheduler.run_once(at(MONDAY, 4, 0))
    db.expire_all()
    assert db.get(JobRun, "evening:old") is None


def test_editing_an_old_journal_note_keeps_its_day(auth, db):
    long_ago = clock.today() - timedelta(days=90)
    entry = JournalEntry(date=long_ago, text="متن قدیمی")
    db.add(entry)
    db.commit()
    auth.post(f"/app/journal/{entry.id}", data={"text": "متن تازه", "date": long_ago.isoformat()})
    db.refresh(entry)
    assert (entry.text, entry.date) == ("متن تازه", long_ago)


def test_tasks_left_from_earlier_days_can_come_to_today(auth, db):
    t = clock.today()
    planner.add_task(db, planner.ensure_day(db, t - timedelta(days=2)), "قبض را بده", None)
    assert "۱ کار مانده از روزهای قبل" in auth.get("/app/").text
    task = db.scalars(select(Task)).one()
    res = auth.post(f"/app/tasks/{task.id}/tomorrow", data={"where": "today"}, follow_redirects=False)
    assert res.headers["location"] == "/app/"
    page = auth.get("/app/").text
    assert "کار مانده از روزهای قبل" not in page and "قبض را بده" in page


def test_a_review_exercise_starts_without_the_old_answer(auth, db):
    from app import practice
    from app.models import ExerciseProgress

    ex = next(e for e in practice.catalog().exercises.values() if e.kind == "code")
    row = ExerciseProgress(exercise_id=ex.id, solved=True, last_code="MY_OLD_ANSWER = 1", due=clock.today())
    db.add(row)
    db.commit()
    assert "MY_OLD_ANSWER" not in auth.get(f"/app/practice/x/{ex.id}").text
    row.due = clock.today() + timedelta(days=3)
    db.commit()
    assert "MY_OLD_ANSWER" in auth.get(f"/app/practice/x/{ex.id}").text


# ---------- Look, caching, no internet ----------


def test_the_look_can_be_light_dark_or_as_the_phone_is(auth):
    auth.post("/app/settings/look", data={"scene": "plain", "look": "light"})
    page = auth.get("/app/").text
    assert "dark.css" not in page and 'content="#ffffff"' in page
    auth.post("/app/settings/look", data={"look": "dark"})
    page = auth.get("/app/login").text  # without a login too
    assert "dark.css" in page and 'name="color-scheme" content="dark"' in page
    auth.post("/app/settings/look", data={"look": "auto"})
    assert 'media="(prefers-color-scheme: dark)"' in auth.get("/app/").text
    auth.post("/app/settings/look", data={"look": "nonsense"})
    assert "dark.css" not in auth.get("/app/").text


def test_pages_are_private_and_versioned_files_are_kept(auth, settings, monkeypatch):
    from dataclasses import replace

    import app.config

    assert auth.get("/app/").headers["cache-control"] == "private, no-cache"
    monkeypatch.setattr(app.config, "settings", replace(settings, version="abc1234"))
    assert "immutable" in auth.get("/app/static/css/app.css?v=abc1234").headers["cache-control"]
    assert "immutable" not in auth.get("/app/static/css/app.css").headers["cache-control"]


def test_the_no_internet_page_and_its_files_exist(client):
    import re

    page = client.get("/app/offline")
    assert page.status_code == 200 and "اینترنت وصل نیست" in page.text
    worker = client.get("/app/sw.js").text
    assert "__VERSION__" not in worker
    files = re.findall(r'"(/app/static/[^"]+)"', worker)
    assert len(files) >= 5
    for path in files:
        assert client.get(path).status_code == 200, path
