"""The look of the app: a design (scene), and light, dark or whatever the phone is set to.

Scenes, chosen in Settings:
  sky    mountains under a sky that follows the real sun: morning, day, evening, night
  silk   a soft light in quiet colours
  color  a plain page with a little colour
  plain  black and white, like samori.tech

The login page needs the choice too, before there is a database session, so it is kept in
memory: loaded at startup, set when Settings saves it, and read again on every scheduler tick
(a restored backup may change it). The colours are in static/css: app.css and dark.css are the
base, glass.css (sky, silk) and color.css go on top, each with its own "-dark" file.
"""

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from app import clock, prefs

LOOKS = {"light": "روشن", "dark": "تیره", "auto": "مثل گوشی"}
SCENES = {"sky": "کوه و آسمان", "silk": "نور نرم", "color": "کمی رنگ", "plain": "ساده"}
_look = "light"
_scene = "sky"

# The colour around the page in a browser (and behind the iPhone's clock): light, dark
THEME = {"silk": ("#4b4fae", "#0d1022"), "color": ("#ffffff", "#101010"), "plain": ("#ffffff", "#101010")}
SKY_THEME = {"morning": "#5a7fb8", "day": "#3f74b5", "evening": "#4b4a8f", "night": "#0a1026"}
# Where the sun is taken from: the city of the active clock (latitude, longitude)
PLACES = {"gregorian": (40.71, -74.01), "jalali": (35.69, 51.39)}


def current() -> str:
    return _look


def scene() -> str:
    return _scene


def set_look(key: str) -> str:
    global _look
    _look = key if key in LOOKS else "light"
    return _look


def set_scene(key: str) -> str:
    global _scene
    _scene = key if key in SCENES else "sky"
    return _scene


def load(db: Session) -> None:
    set_look(prefs.get(db, "look"))
    set_scene(prefs.get(db, "scene"))


# ---------- The sky ----------


def sun_times(d: date, latitude: float, longitude: float) -> tuple[datetime, datetime]:
    """Sunrise and sunset in UTC, right to a few minutes (the usual short formula)."""
    b = 2 * math.pi * (d.timetuple().tm_yday - 81) / 365
    equation = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)  # minutes
    tilt = math.radians(23.45) * math.sin(b)
    lat = math.radians(latitude)
    cos_h = (math.sin(math.radians(-0.833)) - math.sin(lat) * math.sin(tilt)) / (math.cos(lat) * math.cos(tilt))
    half = 4 * math.degrees(math.acos(max(-1.0, min(1.0, cos_h))))  # minutes from noon to sunset
    noon = datetime(d.year, d.month, d.day, tzinfo=UTC) + timedelta(minutes=720 - 4 * longitude - equation)
    return noon - timedelta(minutes=half), noon + timedelta(minutes=half)


def sky(now: datetime) -> tuple[str, datetime]:
    """The part of the day outside right now, and when the next one begins."""
    place = PLACES[clock.current().key]
    today = now.astimezone(clock.tz()).date()
    edges = []
    for d in (today - timedelta(days=1), today, today + timedelta(days=1)):
        up, down = sun_times(d, *place)
        edges += [
            (up - timedelta(minutes=40), "morning"),
            (up + timedelta(hours=2), "day"),
            (down - timedelta(minutes=90), "evening"),
            (down + timedelta(minutes=60), "night"),
        ]
    part = next(name for start, name in reversed(edges) if start <= now)
    return part, next(start for start, _ in edges if start > now)


# ---------- What the page needs ----------


@dataclass(frozen=True)
class Page:
    scene: str
    look: str  # light, dark or auto, after the sky had its say
    sheets: list[tuple[str, str]]  # style sheet, media query ("" for always)
    theme: tuple[str, str]  # browser colour: light, dark
    sky: str = ""
    sky_end: str = ""  # the moment the picture changes, for app.js


def page(scene: str = "") -> Page:
    """`scene` asks for a fixed one (the no-internet page is always plain: it has to stand alone)."""
    scene = scene or _scene
    mode, part, end = _look, "", ""
    theme = THEME.get(scene, ("", ""))
    if scene == "sky":
        part, change = sky(datetime.now(UTC))
        end = change.isoformat(timespec="seconds")
        if part == "night":
            mode = "dark"  # after dark the sky is dark, whatever the setting says
        theme = (SKY_THEME[part], SKY_THEME["night"])
    top = {"sky": "glass", "silk": "glass", "color": "color"}.get(scene, "")
    dark_media = {"light": None, "dark": "", "auto": "(prefers-color-scheme: dark)"}[mode]
    sheets = [("app", "")]
    if dark_media is not None:
        sheets.append(("dark", dark_media))
    if top:
        sheets.append((top, ""))
        if dark_media is not None:
            sheets.append((f"{top}-dark", dark_media))
    return Page(scene, mode, sheets, theme, part, end)
