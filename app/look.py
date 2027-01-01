"""The look of the app: light like the website, dark, or whatever the phone is set to.

The login page needs it too, before there is a database session, so the choice is kept in
memory: loaded at startup, set when Settings saves it, and read again on every scheduler
tick (a restored backup may change it). The colours are in static/css/app.css and dark.css.
"""

from sqlalchemy.orm import Session

from app import prefs

LOOKS = {"light": "روشن", "dark": "تیره", "auto": "مثل گوشی"}
_current = "light"


def current() -> str:
    return _current


def set_look(key: str) -> str:
    global _current
    _current = key if key in LOOKS else "light"
    return _current


def load(db: Session) -> str:
    return set_look(prefs.get(db, "look"))
