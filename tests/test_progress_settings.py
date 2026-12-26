"""Progress page, weekly targets and the Settings sections."""

from datetime import date, time

from sqlalchemy import select

from app import clock, prefs, stats
from app.models import Counter, Routine, TemplateBlock
from tests.conftest import HX


def test_progress_pages_render(auth):
    for kind in ("week", "month", "year"):
        res = auth.get(f"/app/progress?p={kind}")
        assert res.status_code == 200, kind
        assert "ساعت کدنویسی" in res.text
    assert auth.get("/app/progress?p=week&o=-3").status_code == 200


def test_periods_follow_the_persian_calendar():
    clock.set_mode("jalali")
    today = date(2026, 12, 26)  # Saturday, 5 Dey 1405
    week = stats.make_period("week", 0, today)
    assert week.start == today and len(week.buckets) == 7
    month = stats.make_period("month", 0, today)
    assert month.start == date(2026, 12, 22)  # 1 Dey
    assert len(month.buckets) == 30
    year = stats.make_period("year", 0, today)
    assert year.start == date(2026, 3, 21) and len(year.buckets) == 12  # 1 Farvardin 1405
    last_month = stats.make_period("month", -1, today)
    assert last_month.end == date(2026, 12, 21)
    assert month.title == "دی ۱۴۰۵" and year.title == "سال ۱۴۰۵"


def test_periods_follow_the_gregorian_calendar():
    today = date(2026, 12, 26)  # the default mode: Gregorian, New York time
    week = stats.make_period("week", 0, today)
    assert week.start == today and len(week.buckets) == 7  # the week still starts on Saturday
    assert week.subtitles == ["۲۶ دسامبر تا ۱ ژانویه", "۵ دی تا ۱۱ دی"]
    month = stats.make_period("month", 0, today)
    assert (month.start, month.end, month.title) == (date(2026, 12, 1), date(2026, 12, 31), "دسامبر ۲۰۲۶")
    assert len(month.buckets) == 31 and month.buckets[0].label == "۱"
    assert stats.make_period("month", 1, today).start == date(2027, 1, 1)
    assert stats.make_period("month", -12, today).start == date(2025, 12, 1)
    year = stats.make_period("year", 0, today)
    assert (year.start, year.end, year.title) == (date(2026, 1, 1), date(2026, 12, 31), "سال ۲۰۲۶")
    assert len(year.buckets) == 12 and year.buckets[-1].is_today
    assert year.subtitles == ["۱۴۰۴ تا ۱۴۰۵"]


def test_counter_plus_and_minus(auth, db):
    res = auth.post("/app/counters/applications", data={"delta": "1"}, headers=HX)
    assert res.status_code == 200 and 'id="target-applications"' in res.text
    auth.post("/app/counters/applications", data={"delta": "1"}, headers=HX)
    auth.post("/app/counters/applications", data={"delta": "-1"}, headers=HX)
    total = sum(c.value for c in db.scalars(select(Counter)))
    assert total == 1
    assert auth.post("/app/counters/nope", data={"delta": "1"}).status_code == 404


def test_settings_page_and_reminders(auth, db):
    assert auth.get("/app/settings").status_code == 200
    res = auth.post(
        "/app/settings/reminders",
        data={"remind_blocks": "on", "remind_lead_min": "10", "morning_on": "on", "morning_time": "07:45",
              "evening_time": "22:00", "weekly_time": "bad"},
        headers=HX,
    )
    assert "ذخیره شد" in res.text
    p = prefs.get_all(db)
    assert p["remind_lead_min"] == 10 and p["morning_time"] == "07:45"
    assert p["evening_on"] is False and p["weekly_time"] == "18:00"  # a bad time keeps the old one


def test_routines_add_edit_delete(auth, db):
    res = auth.post(
        "/app/settings/routines",
        data={"title": "مرور کارت‌ها", "time": "08:15", "days": ["0", "1", "2"], "remind": "on"},
        headers=HX,
    )
    assert "اضافه شد" in res.text
    r = db.scalars(select(Routine).where(Routine.title == "مرور کارت‌ها")).one()
    assert r.time == time(8, 15) and r.weekdays == 0b111 and r.remind

    res = auth.post(f"/app/settings/routines/{r.id}", data={"title": "مرور", "time": "09:00", "days": []}, headers=HX)
    assert "حداقل یک روز" in res.text

    auth.post(f"/app/settings/routines/{r.id}", data={"title": "مرور", "time": "09:00", "days": ["6"], "active": "on"}, headers=HX)
    db.refresh(r)
    assert r.title == "مرور" and r.weekdays == 1 << 6 and not r.remind and r.active

    rid = r.id
    auth.post(f"/app/settings/routines/{rid}", data={"delete": "1"}, headers=HX)
    db.expire_all()
    assert db.get(Routine, rid) is None


def test_template_and_rest_days(auth, db):
    auth.post("/app/settings/template", data={"title": "ورزش", "kind": "health", "start": "07:00", "end": "07:30", "days": ["0", "2", "4"]}, headers=HX)
    assert db.scalars(select(TemplateBlock).where(TemplateBlock.title == "ورزش")).one()
    res = auth.post("/app/settings/rest-days", data={"days": ["4", "5"]}, headers=HX)
    assert "ذخیره شد" in res.text
    assert prefs.get(db, "rest_days") == [4, 5]
    # Friday is now a rest day for new days
    page = auth.get("/app/day/2030-01-11")
    assert "روز استراحت" in page.text


def test_targets_and_practice_settings(auth, db):
    auth.post("/app/settings/targets", data={"coding_hours": "25", "applications": "999"}, headers=HX)
    targets = prefs.get(db, "targets")
    assert targets["coding_hours"] == 25 and targets["applications"] == 200
    auth.post("/app/settings/practice", data={"practice_goal": "5", "start_level": "2", "unlock_all": "on"}, headers=HX)
    p = prefs.get_all(db)
    assert p["practice_goal"] == 5 and p["start_level"] == 2 and p["unlock_all"]


def test_telegram_connect_never_shows_the_token(auth, db, monkeypatch):
    from app import telegram

    sent = []
    monkeypatch.setattr(telegram, "bot_name", lambda token: "samori_bot")
    monkeypatch.setattr(telegram, "send_message", lambda token, chat, text: sent.append((chat, text)))
    res = auth.post("/app/settings/telegram", data={"token": "123:SECRET-TOKEN", "chat": "42"}, headers=HX)
    assert "وصل شد" in res.text and "@samori_bot" in res.text
    assert "SECRET-TOKEN" not in res.text
    assert "SECRET-TOKEN" not in auth.get("/app/settings").text
    assert sent == [("42", "ربات به برنامه‌ی روزانه وصل شد.")]
    assert prefs.telegram_ready(prefs.get_all(db))

    auth.post("/app/settings/telegram/disconnect", headers=HX)
    assert not prefs.telegram_ready(prefs.get_all(db))


def test_telegram_connect_failure_is_reported(auth, monkeypatch):
    from app import telegram

    def fail(token):
        raise telegram.TelegramError("Unauthorized")

    monkeypatch.setattr(telegram, "bot_name", fail)
    res = auth.post("/app/settings/telegram", data={"token": "bad", "chat": "42"}, headers=HX)
    assert "وصل نشد" in res.text
