"""The calendar setting: Gregorian dates on New York time, or Jalali dates on Tehran time."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app import agenda, assistant, clock, journal, planner, prefs, scheduler
from tests.conftest import HX
from tests.test_plans_journal_assistant import _same

NEW_YORK, TEHRAN = ZoneInfo("America/New_York"), ZoneInfo("Asia/Tehran")
SATURDAY = date(2026, 12, 26)  # 5 Dey 1405
QUIET = {"morning_on": False, "evening_on": False, "remind_blocks": False, "weekly_on": False, "backup_on": False}


def test_the_default_is_gregorian_on_new_york_time():
    assert clock.current().key == "gregorian" and clock.tz() == NEW_YORK
    assert clock.label(SATURDAY) == "شنبه ۲۶ دسامبر ۲۰۲۶"
    assert clock.other_label(SATURDAY) == "۵ دی ۱۴۰۵"
    assert clock.short(SATURDAY) == "۲۶ دسامبر" and clock.day_number(SATURDAY) == "۲۶"


def test_jalali_mode_writes_jalali_dates_on_tehran_time():
    clock.set_mode("jalali")
    assert clock.tz() == TEHRAN
    assert clock.label(SATURDAY) == "شنبه ۵ دی ۱۴۰۵"
    assert clock.other_label(SATURDAY) == "۲۶ دسامبر ۲۰۲۶"
    assert clock.short(SATURDAY) == "۵ دی" and clock.day_number(SATURDAY) == "۵"
    moment = datetime(2026, 12, 26, 20, 0, tzinfo=NEW_YORK)  # already Sunday 04:30 in Tehran
    assert clock.time_of(moment) == "۴:۳۰"
    assert clock.set_mode("nonsense").key == "gregorian"  # an unknown value falls back to the default


def test_settings_switch_the_whole_app(auth, db):
    page = auth.get("/app/settings")
    assert 'id="calendar"' in page.text and "میلادی، به ساعت نیویورک" in page.text

    res = auth.post("/app/settings/calendar", data={"calendar": "jalali"}, headers=HX)
    assert res.status_code == 200 and "ساعت تهران" in res.text
    assert prefs.get(db, "calendar") == "jalali" and clock.tz() == TEHRAN

    today_page = auth.get("/app/")
    assert 'data-tz="Asia/Tehran"' in today_page.text
    assert clock.label(clock.today()) in today_page.text

    bad = auth.post("/app/settings/calendar", data={"calendar": "mars"}, headers=HX)
    assert "انتخاب کن" in bad.text and prefs.get(db, "calendar") == "jalali"

    auth.post("/app/settings/calendar", data={"calendar": "gregorian"}, headers=HX)
    assert 'data-tz="America/New_York"' in auth.get("/app/").text


def test_reminders_fire_on_tehran_time_in_jalali_mode(db, monkeypatch):
    prefs.set_many(db, {**QUIET, "calendar": "jalali"})
    monday = date(2030, 1, 7)
    agenda.add(db, monday, d=monday, at="09:00", title="کلاس", remind=0)

    monkeypatch.setattr(scheduler, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: _same(db))
    nine_in_new_york = datetime.combine(monday, time(9, 0), tzinfo=NEW_YORK)
    assert not any(k.startswith("event:") for k in scheduler.run_once(nine_in_new_york))
    assert clock.tz() == TEHRAN  # the tick read the setting from the database

    nine_in_tehran = datetime.combine(monday, time(9, 0), tzinfo=TEHRAN)  # 00:30 in New York
    assert any(k.startswith("event:") for k in scheduler.run_once(nine_in_tehran.astimezone(NEW_YORK)))


def test_the_day_starts_at_midnight_on_the_active_clock(db):
    prefs.set_many(db, {**QUIET, "morning_on": True, "morning_time": "07:30"})
    late_in_new_york = datetime(2030, 1, 7, 23, 0, tzinfo=NEW_YORK)  # Tuesday 07:30 in Tehran
    assert not scheduler.collect_due(db, late_in_new_york)
    clock.set_mode("jalali")
    keys = [r.key for r in scheduler.collect_due(db, late_in_new_york)]
    assert "morning:2030-01-08" in keys and not any("2030-01-07" in k for k in keys)
    assert planner.get_day(db, date(2030, 1, 8)) is not None


def test_date_pickers_and_the_assistant_follow_the_mode(db):
    assert agenda.date_options(SATURDAY, days=2)[1] == ("2026-12-27", "فردا، یکشنبه ۲۷ دسامبر")
    assert journal.date_options(SATURDAY)[0] == ("2026-12-26", "امروز، شنبه ۲۶ دسامبر")
    prompt = assistant.build_prompt(db, datetime(2026, 12, 26, 9, 0, tzinfo=NEW_YORK), "سلام", [])
    assert "America/New_York time" in prompt and "Gregorian calendar" in prompt
    assert "2026-12-27 | Sunday (tomorrow) | یکشنبه ۲۷ دسامبر ۲۰۲۶" in prompt

    clock.set_mode("jalali")
    assert agenda.date_options(SATURDAY, days=2)[1] == ("2026-12-27", "فردا، یکشنبه ۶ دی")
    prompt = assistant.build_prompt(db, datetime(2026, 12, 26, 9, 0, tzinfo=TEHRAN), "سلام", [])
    assert "Asia/Tehran time" in prompt and "Jalali (Persian) calendar" in prompt
    assert "2026-12-27 | Sunday (tomorrow) | یکشنبه ۶ دی ۱۴۰۵" in prompt
