"""Template weekdays, plans with reminders, the journal, voice to text and the assistant.

OpenRouter is replaced by a fake everywhere: no test spends money.
"""

import json
from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from app import agenda, ai, assistant, backup, clock, planner, prefs, scheduler
from app.models import AICall, AssistantMessage, Day, Event, JournalEntry, Task, TemplateBlock
from app.web import today
from tests.conftest import HX
from tests.test_ai import KEY, FakeResponse, completion

MONDAY, TUESDAY, SATURDAY = date(2030, 1, 7), date(2030, 1, 8), date(2030, 1, 5)  # Saturday = rest day
MON_WED_FRI = 1 << 0 | 1 << 2 | 1 << 4


def at(settings, d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=clock.tz())


@pytest.fixture
def connected(db):
    prefs.set_many(db, {"ai_key": KEY})
    return db


@pytest.fixture
def fake(monkeypatch):
    """Every request that would go to OpenRouter, answered from a queue."""
    sent: list[dict] = []
    replies: list[FakeResponse] = []

    def fake_post(url, **kwargs):
        sent.append({"url": url, **kwargs})
        return replies.pop(0)

    monkeypatch.setattr(ai, "_post", fake_post)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    return sent, replies


def workout(db, days: int = MON_WED_FRI) -> TemplateBlock:
    tb = TemplateBlock(title="ورزش", kind="health", start_time=time(18, 30), end_time=time(20, 0), weekdays=days)
    db.add(tb)
    db.commit()
    return tb


# ---------- Template weekdays and rest days ----------


def test_template_block_only_on_its_weekdays(db):
    workout(db)
    monday = [b.title for b in planner.ensure_day(db, MONDAY).blocks]
    tuesday = [b.title for b in planner.ensure_day(db, TUESDAY).blocks]
    assert "ورزش" in monday and len(monday) == 5
    assert "ورزش" not in tuesday and len(tuesday) == 4


def test_exercise_stays_on_a_rest_day_but_work_does_not(db, settings):
    workout(db, days=127)
    day = planner.ensure_day(db, SATURDAY)
    assert day.is_rest and [b.kind for b in day.blocks] == ["health"]
    # The reminder still comes on the rest day.
    prefs.set_many(db, {"morning_on": False})
    due = scheduler.collect_due(db, at(settings, SATURDAY, 18, 30))
    assert any(r.title == "ورزش" for r in due)
    # Turning it into a work day adds the work blocks, without a second workout.
    planner.set_rest(db, day, False)
    assert sorted(b.kind for b in day.blocks).count("health") == 1 and len(day.blocks) == 5


def test_work_blocks_on_a_day_marked_rest_are_hidden_and_silent(db, settings):
    day = planner.ensure_day(db, MONDAY)
    planner.set_rest(db, day, True)
    assert planner.shown_blocks(day) == []
    prefs.set_many(db, {"morning_on": False})
    assert not any(r.key.startswith("block:") for r in scheduler.collect_due(db, at(settings, MONDAY, 9, 0)))


def test_rest_day_page_shows_the_workout(auth, db):
    workout(db, days=127)
    page = auth.get(f"/app/day/{SATURDAY}")
    assert "روز استراحت" in page.text and "ورزش" in page.text and 'id="timeline"' in page.text


def test_settings_template_weekdays(auth, db):
    res = auth.post("/app/settings/template", data={"title": "باشگاه", "kind": "health", "start": "18:30", "end": "20:00",
                                                    "days": ["0", "2", "4"]}, headers=HX)
    assert "اضافه شد" in res.text
    tb = db.scalars(select(TemplateBlock).where(TemplateBlock.title == "باشگاه")).one()
    assert tb.weekdays == MON_WED_FRI and tb.kind == "health"
    res = auth.post(f"/app/settings/template/{tb.id}", data={"title": "باشگاه", "kind": "health", "start": "18:30",
                                                             "end": "20:00"}, headers=HX)
    assert "حداقل یک روز" in res.text
    db.refresh(tb)
    assert tb.weekdays == MON_WED_FRI


# ---------- Plans ----------


def test_add_plan_with_time_and_without(auth, db):
    tomorrow = today() + timedelta(days=1)
    res = auth.post("/app/plans", data={"title": "دندان‌پزشکی", "date": tomorrow.isoformat(), "time": "10:00",
                                        "end": "11:00", "remind": "60", "note": "کارت بیمه"}, headers=HX)
    assert res.status_code == 200 and "اضافه شد" in res.text and "دندان‌پزشکی" in res.text
    e = db.scalars(select(Event)).one()
    assert (e.date, e.time, e.end_time, e.remind_min, e.note) == (tomorrow, time(10), time(11), 60, "کارت بیمه")

    auth.post("/app/plans", data={"title": "زنگ به مامان", "date": tomorrow.isoformat(), "time": ""}, headers=HX)
    task = db.scalars(select(Task).where(Task.title == "زنگ به مامان")).one()
    assert task.day_date == tomorrow

    res = auth.post("/app/plans", data={"title": "بد", "date": tomorrow.isoformat(), "time": "10:00", "end": "09:00"},
                    headers=HX)
    assert "ساعت پایان" in res.text and 'value="بد"' in res.text  # the form keeps what was typed


def test_edit_done_and_delete_a_plan(auth, db):
    t = today()
    e = agenda.add(db, t, d=t + timedelta(days=2), at="09:00", title="جلسه")
    auth.post(f"/app/plans/{e.id}", data={"title": "جلسه‌ی کاری", "date": (t + timedelta(days=3)).isoformat(),
                                          "time": "15:30", "end": "", "remind": "none", "note": ""}, headers=HX)
    db.refresh(e)
    assert (e.title, e.date, e.time, e.remind_min) == ("جلسه‌ی کاری", t + timedelta(days=3), time(15, 30), None)
    auth.post(f"/app/plans/{e.id}/done", headers=HX)
    db.refresh(e)
    assert e.done
    eid = e.id
    auth.post(f"/app/plans/{eid}", data={"delete": "1"}, headers=HX)
    db.expire_all()
    assert db.get(Event, eid) is None


def test_plan_shows_on_its_day_and_can_be_ticked_there(auth, db):
    t = today()
    e = agenda.add(db, t, d=t, at="23:59", title="دارو")
    page = auth.get("/app/")
    assert 'id="agenda"' in page.text and "دارو" in page.text
    res = auth.post(f"/app/plans/{e.id}/done", data={"where": "day"}, headers=HX)
    assert 'id="agenda"' in res.text and "plan done" in res.text


def test_plan_reminder_at_lead_time_once_and_after_a_change(db, settings, monkeypatch):
    prefs.set_many(db, {"morning_on": False, "evening_on": False, "remind_blocks": False, "backup_on": False})
    e = agenda.add(db, MONDAY, d=MONDAY, at="15:00", title="جلسه", remind=30)
    assert not any(r.key.startswith("event:") for r in scheduler.collect_due(db, at(settings, MONDAY, 14, 29)))
    due = [r for r in scheduler.collect_due(db, at(settings, MONDAY, 14, 30)) if r.key.startswith("event:")]
    assert len(due) == 1 and due[0].title == "جلسه" and "۱۵:۰۰" in due[0].body and due[0].path == "/app/plans"

    monkeypatch.setattr(scheduler, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: _same(db))
    assert any(k.startswith("event:") for k in scheduler.run_once(at(settings, MONDAY, 14, 31)))
    assert not any(k.startswith("event:") for k in scheduler.run_once(at(settings, MONDAY, 14, 32)))  # never twice

    agenda.update(db, e, MONDAY, at="16:00")  # moved: a new reminder at the new time
    assert any(r.key.startswith("event:") for r in scheduler.collect_due(db, at(settings, MONDAY, 15, 30)))
    agenda.toggle_done(db, e)
    assert not any(r.key.startswith("event:") for r in scheduler.collect_due(db, at(settings, MONDAY, 15, 31)))


class _same:
    """Use the test's own session as the scheduler's SessionLocal()."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


def test_day_before_reminder_and_morning_summary(db, settings):
    agenda.add(db, MONDAY, d=TUESDAY, at="08:00", title="پرواز", remind=1440)
    due = scheduler.collect_due(db, at(settings, MONDAY, 8, 0))
    assert any(r.title == "پرواز" and "فردا" in r.body for r in due)
    agenda.add(db, MONDAY, d=MONDAY, at="13:00", title="ناهار با سارا")
    morning = next(r for r in scheduler.collect_due(db, at(settings, MONDAY, 8, 30)) if r.key.startswith("morning"))
    assert "برنامه‌ها" in morning.body and "ناهار با سارا" in morning.body


def test_plan_validation():
    with pytest.raises(planner.PlannerError):
        agenda.clean_date("2031-06-01", MONDAY - timedelta(days=400))
    assert agenda.clean_remind("17") == 15 and agenda.clean_remind(None) is None and agenda.clean_remind("0") == 0
    assert agenda.clean_remind("-5") is None and agenda.clean_remind("5000") == 1440


def test_ics_has_the_alarm_and_follows_the_format(auth, db, settings):
    t = today()
    long_title = "جلسه‌ی خیلی مهم با تیم درباره‌ی پروژه‌ی نمونه‌کار، با یک عنوان بلند"
    e = agenda.add(db, t, d=t + timedelta(days=1), at="10:00", title=long_title, remind=15, note="خط اول\nخط دوم")
    res = auth.get(f"/app/plans/{e.id}.ics")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/calendar")
    body = res.text
    assert "BEGIN:VALARM" in body and "TRIGGER:-PT15M" in body and "\\n" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    unfolded = body.replace("\r\n ", "")
    assert long_title in unfolded.replace("\\,", ",")


# ---------- Journal ----------


def test_journal_add_edit_delete(auth, db):
    res = auth.post("/app/journal", data={"text": "امروز حلقه‌ها را یاد گرفتم.\nحس خوبی دارم.", "mood": "4",
                                          "date": today().isoformat()}, follow_redirects=False)
    assert res.status_code == 303 and "saved=1" in res.headers["location"]
    entry = db.scalars(select(JournalEntry)).one()
    assert entry.mood == 4 and entry.date == today()
    page = auth.get("/app/journal?saved=1")
    assert "حس خوبی دارم" in page.text and "ذخیره شد" in page.text and "خوب" in page.text

    res = auth.post("/app/journal", data={"text": "   "}, follow_redirects=False)
    assert "error=1" in res.headers["location"]

    auth.post(f"/app/journal/{entry.id}", data={"text": "متن تازه", "mood": "9"})
    db.refresh(entry)
    assert entry.text == "متن تازه" and entry.mood is None
    eid = entry.id
    auth.post(f"/app/journal/{eid}", data={"delete": "1"})
    db.expire_all()
    assert db.get(JournalEntry, eid) is None


def test_journal_cannot_be_dated_in_the_future(auth, db):
    auth.post("/app/journal", data={"text": "یادداشت", "date": (today() + timedelta(days=5)).isoformat()})
    assert db.scalars(select(JournalEntry)).one().date == today()


# ---------- Voice to text ----------


def test_voice_needs_login_and_a_key(client, auth, db):
    client.cookies.clear()
    assert client.post("/app/voice", content=b"x", headers={"Content-Type": "audio/mp4"}).status_code == 401
    auth.post("/app/login", data={"password": "correct horse battery staple"})
    res = auth.post("/app/voice", content=b"x", headers={"Content-Type": "audio/mp4"})
    assert res.status_code == 400 and "وصل نیست" in res.json()["error"]


def test_voice_to_text(auth, connected, fake):
    sent, replies = fake
    replies.append(FakeResponse(200, {"text": " فردا ساعت ده دکتر دارم ", "usage": {"seconds": 4.2, "cost": 0.0002}}))
    res = auth.post("/app/voice", content=b"\x00\x01audio", headers={"Content-Type": "audio/mp4;codecs=mp4a"})
    assert res.status_code == 200 and res.json() == {"text": "فردا ساعت ده دکتر دارم"}
    body = sent[0]["json"]
    assert sent[0]["url"] == ai.STT_URL
    assert body["input_audio"]["format"] == "m4a" and body["language"] == "fa"
    assert body["model"] == ai.DEFAULT_STT_MODEL and body["provider"]["data_collection"] == "deny"
    call = connected.scalars(select(AICall)).one()
    assert call.purpose == "voice" and call.ok and call.cost == 0.0002
    assert "دکتر" not in json.dumps(call.result, ensure_ascii=False)  # the words are not kept in the log


def test_voice_rejects_unknown_formats_and_counts_toward_the_cap(auth, connected, fake):
    res = auth.post("/app/voice", content=b"x", headers={"Content-Type": "video/quicktime"})
    assert res.status_code == 400 and "پشتیبانی" in res.json()["error"]
    prefs.set_many(connected, {"ai_daily_limit": 1})
    _, replies = fake
    replies.append(FakeResponse(200, {"text": "سلام", "usage": {"seconds": 1, "cost": 0.0001}}))
    assert auth.post("/app/voice", content=b"x", headers={"Content-Type": "audio/webm"}).status_code == 200
    res = auth.post("/app/voice", content=b"x", headers={"Content-Type": "audio/webm"})
    assert res.status_code == 400 and "سقف" in res.json()["error"]


# ---------- Assistant ----------



def action(kind: str, **fields) -> dict:
    base = {"type": kind, "id": None, "date": None, "time": None, "end_time": None, "title": None, "note": None,
            "remind_min": None, "text": None}
    base.update(fields)
    return base


def turn(reply: str, *actions) -> FakeResponse:
    return completion({"reply": reply, "actions": list(actions)}, cost=0.0003)


def test_assistant_carries_out_actions_and_keeps_them(connected, fake, settings):
    sent, replies = fake
    now = at(settings, MONDAY, 9, 0)
    replies.append(turn(
        "فردا ساعت ۱۰ دندان‌پزشکی و پنجشنبه ساعت ۱۷:۳۰ قهوه با علی را گذاشتم.",
        action("add_event", date="2030-01-08", time="10:00", title="دندان‌پزشکی", remind_min=60),
        action("add_event", date="2030-01-10", time="17:30", end_time="18:30", title="قهوه با علی", remind_min=30),
        action("add_task", date="2030-01-08", title="خرید نان"),
        action("add_journal", date="2030-01-07", text="امروز صبح زود بیدار شدم."),
        action("add_event", date="2030-13-40", time="10:00", title="تاریخ خراب"),
    ))
    user_msg, reply = assistant.send(connected, prefs.get_all(connected), "فردا ساعت ده دندون دارم...", now)

    events = connected.scalars(select(Event).order_by(Event.date)).all()
    assert [(e.title, e.date, e.time, e.remind_min, e.source) for e in events] == [
        ("دندان‌پزشکی", TUESDAY, time(10), 60, "assistant"),
        ("قهوه با علی", date(2030, 1, 10), time(17, 30), 30, "assistant"),
    ]
    assert connected.scalars(select(Task).where(Task.title == "خرید نان")).one().day_date == TUESDAY
    assert connected.scalars(select(JournalEntry)).one().text == "امروز صبح زود بیدار شدم."
    assert [a["ok"] for a in reply.actions] == [True, True, True, True, False]
    assert reply.actions[0]["label"].startswith("برنامه‌ی تازه، فردا")
    assert "انجام نشد" in reply.actions[4]["label"]

    body = sent[0]["json"]
    assert body["response_format"]["json_schema"]["strict"] is True
    prompt = body["messages"][1]["content"]
    assert "2030-01-08 | Tuesday (tomorrow)" in prompt and "فردا ساعت ده دندون دارم" in prompt
    call = connected.get(AICall, reply.call_id)
    assert call.purpose == "assistant" and call.ok and call.cost == 0.0003


def test_assistant_sees_plans_and_history_and_can_change_them(connected, fake, settings):
    sent, replies = fake
    now = at(settings, MONDAY, 9, 0)
    e = agenda.add(connected, MONDAY, d=TUESDAY, at="10:00", title="دکتر", remind=30)
    p = prefs.get_all(connected)

    replies.append(turn("ساعتش را ۱۷ کردم.", action("update_event", id=e.id, time="17:00")))
    _, reply = assistant.send(connected, p, "ساعت دکتر را پنج عصر کن", now)
    connected.refresh(e)
    assert e.time == time(17) and e.title == "دکتر" and e.remind_min == 30
    assert f"[id {e.id}] 2030-01-08 10:00 | دکتر" in sent[0]["json"]["messages"][1]["content"]

    assert assistant.undo(connected, reply, 0)
    connected.refresh(e)
    assert e.time == time(10)
    assert not assistant.undo(connected, reply, 0)  # only once

    replies.append(turn("حذفش کردم.", action("delete_event", id=e.id)))
    _, reply = assistant.send(connected, p, "دکتر را پاک کن", now)
    assert connected.get(Event, e.id) is None
    second_prompt = sent[1]["json"]["messages"][1]["content"]
    assert "Earlier messages:" in second_prompt and "ساعت دکتر را پنج عصر کن" in second_prompt
    assert assistant.undo(connected, reply, 0)
    back = connected.scalars(select(Event)).one()
    assert (back.title, back.time, back.remind_min) == ("دکتر", time(10), 30)


def test_assistant_ignores_unknown_ids_and_bad_answers(connected, fake, settings):
    _, replies = fake
    now = at(settings, MONDAY, 9, 0)
    p = prefs.get_all(connected)
    replies.append(turn("حذف شد.", action("delete_event", id=999), {"type": "drop_database"}))
    _, reply = assistant.send(connected, p, "همه را پاک کن", now)
    assert len(reply.actions) == 1 and not reply.actions[0]["ok"]

    replies.append(completion("not json at all"))
    with pytest.raises(ai.AIError):
        assistant.send(connected, p, "سلام", now)
    assert connected.scalars(select(AssistantMessage).where(AssistantMessage.text == "سلام")).first() is None
    failed = connected.scalars(select(AICall).where(AICall.ok.is_(False))).one()
    assert failed.cost > 0  # a paid but unusable answer is still counted


def test_assistant_routes(auth, connected, fake):
    _, replies = fake
    assert "دستیار" in auth.get("/app/assistant").text
    replies.append(turn("فردا برنامه‌ای نداری."))
    res = auth.post("/app/assistant", data={"text": "فردا چی دارم؟"}, headers=HX)
    assert res.status_code == 200 and res.headers.get("HX-Trigger") == "assistant-sent"
    assert "فردا چی دارم؟" in res.text and "برنامه‌ای نداری" in res.text

    replies.append(turn("گذاشتم.", action("add_event", date=(today() + timedelta(days=1)).isoformat(), time="09:00",
                                          title="ورزش صبح", remind_min=None)))
    auth.post("/app/assistant", data={"text": "فردا نه صبح ورزش"}, headers=HX)
    msg = connected.scalars(select(AssistantMessage).where(AssistantMessage.role == "assistant")
                            .order_by(AssistantMessage.id.desc())).first()
    res = auth.post(f"/app/assistant/{msg.id}/undo/0", headers=HX)
    assert "برگشت" in res.text and connected.scalars(select(Event)).first() is None

    auth.post("/app/assistant/clear")
    connected.expire_all()
    assert connected.scalars(select(AssistantMessage)).first() is None


def test_assistant_without_a_key(auth, db):
    page = auth.get("/app/assistant")
    assert "هنوز وصل نیست" in page.text
    res = auth.post("/app/assistant", data={"text": "سلام"}, headers=HX)
    assert "وصل نیست" in res.text and "HX-Trigger" not in res.headers


def test_assistant_reply_keeps_latin_on_its_own_line():
    msg = AssistantMessage(role="assistant", text="جلسه با John ساعت ۵ است.")
    kinds = [p.kind for p in assistant.bubble(msg).parts]
    assert kinds == ["p", "code", "p"]


# ---------- Everything else ----------


def test_pages_tabs_and_microphone_permission(auth):
    for path in ("/app/plans", "/app/journal", "/app/assistant"):
        res = auth.get(path)
        assert res.status_code == 200, path
        assert 'href="/app/assistant"' in res.text and 'href="/app/settings"' in res.text
    assert "microphone=(self)" in auth.get("/app/plans").headers["permissions-policy"]


def test_backup_includes_the_new_tables(db):
    agenda.add(db, MONDAY, d=MONDAY, at="10:00", title="جلسه")
    data = backup.export_data(db)
    for table in ("events", "journal_entries", "assistant_messages"):
        assert table in data["tables"]
    assert data["tables"]["events"][0]["title"] == "جلسه"
    counts = backup.restore_data(db, json.loads(json.dumps(data)))
    assert counts["events"] == 1 and db.scalars(select(Event)).one().title == "جلسه"


def test_rest_days_untouched_for_days_already_made(db):
    planner.ensure_day(db, MONDAY)
    workout(db)
    assert len(db.get(Day, MONDAY).blocks) == 4  # the template applies to new days only
