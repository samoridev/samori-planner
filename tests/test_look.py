"""The designs (scenes) and the sky that follows the real sun."""

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import clock, look

STATIC = Path(look.__file__).parent / "static"


def at(text: str, zone: str = "America/New_York") -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone))


@pytest.mark.parametrize(
    ("place", "day", "sunrise", "sunset"),
    [  # from the almanac
        ("gregorian", "2027-01-01", "07:20", "16:39"),
        ("gregorian", "2027-06-21", "05:25", "20:31"),
        ("jalali", "2027-01-01", "07:14", "17:02"),
        ("jalali", "2027-06-21", "04:49", "19:24"),
    ],
)
def test_the_sun_rises_and_sets_when_it_really_does(place, day, sunrise, sunset):
    zone = clock.MODES[place].tz.key
    up, down = look.sun_times(date.fromisoformat(day), *look.PLACES[place])
    assert abs(up - at(f"{day}T{sunrise}", zone)) < timedelta(minutes=6)
    assert abs(down - at(f"{day}T{sunset}", zone)) < timedelta(minutes=6)


def test_the_sky_goes_through_the_day():
    parts = {t: look.sky(at(f"2027-01-01T{t}"))[0] for t in ("03:00", "07:30", "12:00", "16:00", "17:10", "19:00", "23:59")}
    assert parts == {
        "03:00": "night", "07:30": "morning", "12:00": "day", "16:00": "evening", "17:10": "evening",
        "19:00": "night", "23:59": "night",
    }
    assert look.sky(at("2027-06-21T18:30"))[0] == "day"  # the same hour is still bright in summer


def test_the_page_knows_when_the_sky_changes_next():
    now = at("2027-01-01T00:10")
    seen = []
    for _ in range(5):
        part, now = look.sky(now)
        seen.append(part)
    assert seen == ["night", "morning", "day", "evening", "night"]


def test_the_sky_follows_the_city_of_the_clock():
    noon_in_new_york = at("2027-01-01T12:00")
    assert look.sky(noon_in_new_york)[0] == "day"
    clock.set_mode("jalali")
    assert look.sky(noon_in_new_york)[0] == "night"  # 20:30 in Tehran


@pytest.mark.parametrize("scene", list(look.SCENES))
def test_every_scene_is_saved_and_its_files_exist(auth, scene):
    auth.post("/app/settings/look", data={"scene": scene, "look": "auto"})
    html = auth.get("/app/").text
    assert f'data-scene="{scene}"' in html
    sheets = re.findall(r'href="(/app/static/css/[^"]+)"', html)
    assert sheets[0].startswith("/app/static/css/app.css") and len(sheets) == (2 if scene == "plain" else 4)
    for sheet in sheets:
        assert auth.get(sheet).status_code == 200, sheet
    assert ('class="scene"' in html) == (scene in ("sky", "silk"))
    settings = auth.get("/app/settings").text
    assert re.search(rf'name="scene" value="{scene}" checked', settings)
    assert (STATIC / "img" / f"pick-{scene}.webp").is_file()


def test_settings_say_whose_sun_it_is(auth):
    assert "خورشید در نیویورک" in auth.get("/app/settings").text
    clock.set_mode("jalali")
    assert "خورشید در تهران" in auth.get("/app/settings").text


def test_every_picture_in_the_styles_exists():
    for sheet in (STATIC / "css").glob("*.css"):
        for path in re.findall(r'url\("(\.\./img/[^"]+)"\)', sheet.read_text(encoding="utf-8")):
            assert (sheet.parent / path).resolve().is_file(), path


def test_the_sky_is_dark_at_night_and_has_its_own_picture_by_day(auth, monkeypatch):
    auth.post("/app/settings/look", data={"scene": "sky", "look": "light"})
    later = datetime.now(UTC) + timedelta(hours=1)
    monkeypatch.setattr(look, "sky", lambda now: ("evening", later))
    html = auth.get("/app/").text
    assert 'data-sky="evening"' in html and "glass-dark.css" not in html
    assert f'data-sky-end="{later.isoformat(timespec="seconds")}"' in html
    monkeypatch.setattr(look, "sky", lambda now: ("night", later))
    html = auth.get("/app/").text
    assert 'data-sky="night"' in html and "glass-dark.css" in html and 'name="color-scheme" content="dark"' in html


def test_saving_only_the_light_keeps_the_scene_and_nonsense_is_ignored(auth):
    auth.post("/app/settings/look", data={"scene": "silk", "look": "light"})
    auth.post("/app/settings/look", data={"look": "dark"})
    assert look.scene() == "silk" and look.current() == "dark"
    auth.post("/app/settings/look", data={"scene": "<b>", "look": "dark"})
    assert look.scene() == "sky"


def test_the_no_internet_page_needs_no_picture(client):
    html = client.get("/app/offline").text
    assert 'data-scene="plain"' in html and "glass.css" not in html


def test_an_empty_day_has_no_dot_on_the_ring(auth):
    assert 'class="ring-fg zero"' in auth.get("/app/").text
