"""Shared web helpers: templates, the current day, and HTMX-or-redirect answers."""

from datetime import date, datetime
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app import clock, config, dates, look, planner, practice

BASE_DIR = Path(__file__).parent

templates = Jinja2Templates(directory=BASE_DIR / "templates")
env = templates.env
env.filters["fa"] = dates.fa_digits
env.filters["t"] = dates.time_fa
env.filters["hhmm"] = dates.hhmm
env.filters["dur"] = dates.duration_fa
env.filters["hours"] = dates.hours_fa
# Dates in the active calendar (Settings: Jalali on Tehran time, or Gregorian on New York time)
env.filters["dlong"] = clock.label
env.filters["dshort"] = clock.short
env.filters["money"] = dates.money_fa
env.filters["clock"] = clock.time_of
env.globals.update(
    version=config.settings.version,
    kind_labels=planner.KIND_LABELS,
    weekday_letters=dates.WEEKDAY_LETTERS,
    weekday_names=dates.WEEKDAYS,
    week_order=dates.WEEK_ORDER,
    actual_minutes=planner.actual_minutes,
    planned_minutes=planner.planned_minutes,
)
EXERCISE_KIND_LABELS = {
    "predict": "خروجی چیست؟",
    "parsons": "مرتب کردن خط‌ها",
    "code": "نوشتن کد",
}
env.globals["exercise_kinds"] = EXERCISE_KIND_LABELS
# The app's clock for the page scripts ("45 minutes left"), which must not use the phone's own.
env.globals["clock_tz"] = lambda: clock.tz().key
env.globals["look_page"] = look.page


def now_local() -> datetime:
    return clock.now()


def today() -> date:
    return now_local().date()


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def render(request: Request, name: str, context: dict | None = None, status_code: int = 200) -> Response:
    return templates.TemplateResponse(request, name, context or {}, status_code=status_code)


def back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def day_url(d: date) -> str:
    return "/app/" if d == today() else f"/app/day/{d.isoformat()}"


def parse_day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise HTTPException(status_code=404) from None


def not_found() -> HTTPException:
    return HTTPException(status_code=404)


def exercise_or_404(exercise_id: str) -> practice.Exercise:
    ex = practice.catalog().exercises.get(exercise_id)
    if ex is None:
        raise not_found()
    return ex
