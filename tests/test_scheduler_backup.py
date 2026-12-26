"""Reminders at the right time, never twice, and backups that restore."""

import gzip
import json
from datetime import date, datetime, time

from sqlalchemy import select

from app import backup, planner, prefs, scheduler
from app.models import Day, Routine, Task

MONDAY = date(2030, 1, 7)


def at(settings, hour, minute=0, day=MONDAY):
    return datetime.combine(day, time(hour, minute), tzinfo=settings.timezone)


def keys(reminders):
    return [r.key for r in reminders]


def test_block_reminder_at_start_time_once(db, settings, monkeypatch):
    sent = []
    monkeypatch.setattr(scheduler, "deliver", lambda db, title, body, path="/app/", badge=None: sent.append(title))
    prefs.set_many(db, {"morning_on": False, "evening_on": False, "backup_on": False})
    db.query(Routine).delete()
    db.commit()

    assert scheduler.run_once(at(settings, 8, 59)) == []
    ran = scheduler.run_once(at(settings, 9, 1))
    assert len(ran) == 1 and ran[0].startswith("block:")
    assert sent == ["پایتون و یادگیری فنی"]
    assert scheduler.run_once(at(settings, 9, 2)) == []  # never twice


def test_late_reminders_are_skipped(db, settings):
    prefs.set_many(db, {"morning_on": False})
    due = scheduler.collect_due(db, at(settings, 9, 20))  # 20 minutes late
    assert not any(k.startswith("block:") for k in keys(due))


def test_lead_time_and_done_blocks(db, settings):
    prefs.set_many(db, {"remind_lead_min": 10, "morning_on": False})
    due = scheduler.collect_due(db, at(settings, 8, 51))
    assert any(k.startswith("block:") for k in keys(due))
    day = planner.ensure_day(db, MONDAY)
    planner.block_action(db, day.blocks[0], "done")
    assert not any(k.startswith("block:") for k in keys(scheduler.collect_due(db, at(settings, 8, 51))))


def test_routine_and_summary_reminders(db, settings):
    workout = db.scalars(select(Routine).where(Routine.time == time(7, 30))).one()
    due = scheduler.collect_due(db, at(settings, 7, 30))
    assert f"routine:{workout.id}:{MONDAY}" in keys(due)
    planner.toggle_routine(db, workout, MONDAY)  # already done: no reminder
    assert f"routine:{workout.id}:{MONDAY}" not in keys(scheduler.collect_due(db, at(settings, 7, 31)))

    morning = next(r for r in scheduler.collect_due(db, at(settings, 8, 30)) if r.key.startswith("morning"))
    assert "۴ بلوک" in morning.body and "۱۰ ساعت" in morning.body
    assert any(r.key.startswith("evening") for r in scheduler.collect_due(db, at(settings, 21, 30)))


def test_weekly_review_only_on_sunday(db, settings):
    sunday = date(2030, 1, 13)
    assert any(k.startswith("weekly") for k in keys(scheduler.collect_due(db, at(settings, 18, 0, sunday))))
    assert not any(k.startswith("weekly") for k in keys(scheduler.collect_due(db, at(settings, 18, 0))))


def test_rest_day_has_no_block_reminders(db, settings):
    saturday = date(2030, 1, 5)
    assert not any(k.startswith("block:") for k in keys(scheduler.collect_due(db, at(settings, 9, 0, saturday))))


def test_nightly_backup_runs_once_and_sends_to_telegram(db, settings, monkeypatch):
    from app import telegram

    sent = []
    monkeypatch.setattr(telegram, "send_document", lambda token, chat, name, content, caption: sent.append(name))
    prefs.set_many(db, {"telegram_token": "t", "telegram_chat": "1", "morning_on": False, "evening_on": False})
    db.query(Routine).delete()
    db.commit()

    assert scheduler.run_once(at(settings, 2, 59)) == []
    assert scheduler.run_once(at(settings, 3, 0)) == [f"backup:{MONDAY}"]
    assert scheduler.run_once(at(settings, 3, 1)) == []
    assert len(sent) == 1 and len(backup.list_local()) == 1


def test_backup_restores_everything_except_secrets(db, settings):
    day = planner.ensure_day(db, MONDAY)
    planner.add_task(db, day, "یک کار", day.blocks[0].id)
    planner.block_action(db, day.blocks[0], "start")
    prefs.set_many(db, {"telegram_token": "secret", "practice_goal": 7})

    name, content = backup.make_backup(db)
    data = json.loads(gzip.decompress(content))
    assert all(row["key"] != "telegram_token" for row in data["tables"]["prefs"])

    planner.add_task(db, day, "بعد از پشتیبان", None)
    counts = backup.restore_data(db, backup.read_backup(content))
    assert counts["blocks"] == 4 and counts["tasks"] == 1
    titles = [t.title for t in db.scalars(select(Task))]
    assert titles == ["یک کار"]
    restored = db.get(Day, MONDAY)
    assert restored.blocks[0].started_at is not None
    assert prefs.get(db, "practice_goal") == 7
    assert prefs.get(db, "telegram_token") == "secret"  # kept from the live database


def test_backup_download_and_button(auth):
    res = auth.get("/app/settings/backup/download")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/gzip"
    assert json.loads(gzip.decompress(res.content))["format"] == backup.FORMAT
    res = auth.post("/app/settings/backup/now", headers={"HX-Request": "true"})
    assert "پشتیبان روی سرور ساخته شد" in res.text
