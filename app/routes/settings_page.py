"""The Settings tab. Each section is its own small form that saves on its own."""

import math

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import ai, backup, clock, config, dates, look, planner, practice, prefs, push, scheduler, stats, telegram
from app.auth import require_page_login
from app.db import get_db
from app.models import JobRun, Routine, TemplateBlock
from app.web import back, is_htmx, not_found, render

router = APIRouter(dependencies=[Depends(require_page_login)])


def _context(db: Session) -> dict:
    p = prefs.get_all(db)
    last = db.get(JobRun, "backup:last")
    return {
        "tab": "settings",
        "p": p,
        "template": planner.template_blocks(db),
        "routines": list(db.scalars(select(Routine).order_by(Routine.time, Routine.id))),
        "levels": practice.catalog().levels,
        "backups": backup.list_local()[:5],
        "last_backup": last.ran_at.astimezone(clock.tz()) if last else None,
        "telegram_ready": prefs.telegram_ready(p),
        "ai_ready": ai.ready(p),
        "ai_usage": ai.usage(db),
        "ai_models": list(ai.MODELS.values()),
        "stt_models": list(ai.STT_MODELS.values()),
        "push_count": push.count(db),
        "targets_meta": stats.TARGETS,
        "kinds": planner.KIND_LABELS,
        "vapid_public_key": config.settings.vapid_public_key,
        "mask_days": planner.mask_days,
        "mode": clock.current(),
        "looks": look.LOOKS,
        "scenes": look.SCENES,
        "sun_city": clock.current().city,
        "modes": [(m, clock.preview(m)) for m in clock.MODES.values()],
    }


def _section(request: Request, db: Session, name: str, note: str = "", error: str = "") -> Response:
    if not is_htmx(request):
        return back(f"/app/settings#{name}")
    ctx = _context(db)
    ctx.update(note=note, error=error)
    return render(request, f"settings/{name}.html", ctx)


@router.get("/app/settings")
def settings_page(request: Request, db: Session = Depends(get_db)):
    return render(request, "settings.html", _context(db))


def _time_or(value: str, fallback: str) -> str:
    try:
        return dates.hhmm(dates.parse_hhmm(value))
    except ValueError:
        return fallback


# ---------- Look ----------


@router.post("/app/settings/look")
def save_look(
    choice: str = Form("light", alias="look"), scene: str = Form(""), db: Session = Depends(get_db)
):
    prefs.set_many(db, {"look": look.set_look(choice), "scene": look.set_scene(scene or look.scene())})
    return back("/app/settings#look")


# ---------- Calendar and clock ----------


@router.post("/app/settings/calendar")
async def save_calendar(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    key = form.get("calendar", "")
    if key not in clock.MODES:
        return _section(request, db, "calendar", error="یکی از دو حالت را انتخاب کن.")
    prefs.set_many(db, {"calendar": key})
    mode = clock.set_mode(key)
    return _section(request, db, "calendar", note=f"ذخیره شد. از حالا همه‌چیز به ساعت {mode.city} است.")


# ---------- Reminders ----------


@router.post("/app/settings/reminders")
async def save_reminders(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    p = prefs.get_all(db)
    lead = form.get("remind_lead_min", "0")
    changes = {
        "remind_blocks": form.get("remind_blocks") == "on",
        "remind_lead_min": int(lead) if lead in ("0", "5", "10", "15") else 0,
        "telegram_copy": form.get("telegram_copy") == "on",
    }
    for key in ("morning", "evening", "weekly"):
        changes[f"{key}_on"] = form.get(f"{key}_on") == "on"
        changes[f"{key}_time"] = _time_or(form.get(f"{key}_time", ""), p[f"{key}_time"])
    prefs.set_many(db, changes)
    return _section(request, db, "reminders", note="ذخیره شد.")


# ---------- Routines ----------


def _routine_fields(form) -> tuple[str, object, int, bool]:
    title = planner.clean_title(form.get("title", ""))
    at = dates.parse_hhmm(form.get("time", ""))
    days = [int(x) for x in form.getlist("days") if x.isdigit()]
    mask = planner.weekdays_mask(days)
    if not mask:
        raise planner.PlannerError("حداقل یک روز را انتخاب کن.")
    return title, at, mask, form.get("remind") == "on"


@router.post("/app/settings/routines")
async def add_routine(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        title, at, mask, remind = _routine_fields(form)
    except planner.PlannerError as exc:
        return _section(request, db, "routines", error=str(exc))
    except ValueError:
        return _section(request, db, "routines", error="ساعت نامعتبر است.")
    db.add(Routine(title=title, time=at, weekdays=mask, remind=remind))
    db.commit()
    return _section(request, db, "routines", note="اضافه شد.")


@router.post("/app/settings/routines/{routine_id}")
async def save_routine(request: Request, routine_id: int, db: Session = Depends(get_db)):
    routine = db.get(Routine, routine_id)
    if routine is None:
        raise not_found()
    form = await request.form()
    if form.get("delete"):
        db.delete(routine)
        db.commit()
        return _section(request, db, "routines", note="حذف شد.")
    try:
        routine.title, routine.time, routine.weekdays, routine.remind = _routine_fields(form)
    except planner.PlannerError as exc:
        db.rollback()
        return _section(request, db, "routines", error=str(exc))
    except ValueError:
        db.rollback()
        return _section(request, db, "routines", error="ساعت نامعتبر است.")
    routine.active = form.get("active") == "on"
    db.commit()
    return _section(request, db, "routines", note="ذخیره شد.")


# ---------- Day template and rest days ----------


def _block_fields(form):
    title = planner.clean_title(form.get("title", ""))
    start, end = dates.parse_hhmm(form.get("start", "")), dates.parse_hhmm(form.get("end", ""))
    planner.check_times(start, end)
    days = [int(x) for x in form.getlist("days") if x.isdigit()]
    mask = planner.weekdays_mask(days)
    if not mask:
        raise planner.PlannerError("حداقل یک روز را انتخاب کن.")
    return title, planner.clean_kind(form.get("kind", "other")), start, end, mask


@router.post("/app/settings/template")
async def add_template_block(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    try:
        title, kind, start, end, mask = _block_fields(form)
    except planner.PlannerError as exc:
        return _section(request, db, "template", error=str(exc))
    except ValueError:
        return _section(request, db, "template", error="ساعت نامعتبر است.")
    planner.add_template_block(db, title, kind, start, end, mask, from_date=clock.today())
    return _section(request, db, "template", note="اضافه شد. از امروز در روزهای انتخاب‌شده می‌آید.")


@router.post("/app/settings/template/{block_id}")
async def save_template_block(request: Request, block_id: int, db: Session = Depends(get_db)):
    tb = db.get(TemplateBlock, block_id)
    if tb is None:
        raise not_found()
    form = await request.form()
    if form.get("delete"):
        db.delete(tb)
        db.commit()
        return _section(request, db, "template", note="حذف شد.")
    try:
        tb.title, tb.kind, tb.start_time, tb.end_time, tb.weekdays = _block_fields(form)
    except planner.PlannerError as exc:
        db.rollback()
        return _section(request, db, "template", error=str(exc))
    except ValueError:
        db.rollback()
        return _section(request, db, "template", error="ساعت نامعتبر است.")
    db.commit()
    return _section(request, db, "template", note="ذخیره شد.")


@router.post("/app/settings/rest-days")
async def save_rest_days(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    days = sorted({int(x) for x in form.getlist("days") if x.isdigit() and 0 <= int(x) <= 6})
    if len(days) > 3:
        return _section(request, db, "template", error="حداکثر سه روز استراحت.")
    prefs.set_many(db, {"rest_days": days})
    return _section(request, db, "template", note="روزهای استراحت ذخیره شد.")


# ---------- Targets and practice ----------


def _int(value, low: int, high: int, fallback: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return fallback


@router.post("/app/settings/targets")
async def save_targets(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    old = prefs.get(db, "targets")
    targets = {key: _int(form.get(key), 0, 200, old.get(key, 0)) for key, _, _ in stats.TARGETS}
    prefs.set_many(db, {"targets": targets})
    return _section(request, db, "targets", note="ذخیره شد.")


@router.post("/app/settings/practice")
async def save_practice(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    levels = [lv.n for lv in practice.catalog().levels]
    prefs.set_many(
        db,
        {
            "practice_goal": _int(form.get("practice_goal"), 1, 20, 3),
            "start_level": _int(form.get("start_level"), min(levels), max(levels), 1),
            "unlock_all": form.get("unlock_all") == "on",
        },
    )
    return _section(request, db, "practice", note="ذخیره شد.")


# ---------- Telegram ----------


@router.post("/app/settings/telegram")
async def connect_telegram(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    token = (form.get("token") or "").strip() or prefs.get(db, "telegram_token")
    chat = (form.get("chat") or "").strip()
    if not token or not chat:
        return _section(request, db, "telegram", error="کلید ربات و شناسه‌ی چت هر دو لازم‌اند.")
    try:
        name = await run_in_threadpool(telegram.bot_name, token)
        await run_in_threadpool(telegram.send_message, token, chat, "ربات به برنامه‌ی روزانه وصل شد.")
    except telegram.TelegramError:
        return _section(request, db, "telegram", error="وصل نشد. کلید ربات یا شناسه‌ی چت را دوباره بررسی کن.")
    prefs.set_many(db, {"telegram_token": token, "telegram_chat": chat, "telegram_bot": name})
    return _section(request, db, "telegram", note="وصل شد. یک پیام آزمایشی در تلگرام فرستاده شد.")


@router.post("/app/settings/telegram/disconnect")
def disconnect_telegram(request: Request, db: Session = Depends(get_db)):
    prefs.set_many(db, {"telegram_token": "", "telegram_chat": "", "telegram_bot": "", "telegram_copy": False})
    return _section(request, db, "telegram", note="اتصال قطع شد.")


# ---------- AI ----------


@router.post("/app/settings/ai")
async def connect_ai(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    key = (form.get("key") or "").strip()
    if not key:
        return _section(request, db, "ai", error="کلید را وارد کن.")
    try:
        await run_in_threadpool(ai.check_key, key)
    except ai.AIError as exc:
        return _section(request, db, "ai", error=str(exc))
    prefs.set_many(db, {"ai_key": key})
    return _section(request, db, "ai", note="وصل شد. حالا دستیار، ضبط صدا و بازخورد تمرین‌ها کار می‌کنند.")


@router.post("/app/settings/ai/options")
async def save_ai_options(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    p = prefs.get_all(db)
    model = form.get("model", "")
    try:
        budget = float(form.get("budget", ""))
    except ValueError:
        budget = math.nan
    budget = min(max(budget, 0.1), 50.0) if math.isfinite(budget) else p["ai_monthly_budget"]
    stt = form.get("stt_model", "")
    prefs.set_many(
        db,
        {
            "ai_model": model if model in ai.MODELS else p["ai_model"],
            "ai_stt_model": stt if stt in ai.STT_MODELS else p["ai_stt_model"],
            "ai_daily_limit": _int(form.get("daily_limit"), 1, 200, p["ai_daily_limit"]),
            "ai_monthly_budget": round(budget, 2),
        },
    )
    return _section(request, db, "ai", note="ذخیره شد.")


@router.post("/app/settings/ai/disconnect")
def disconnect_ai(request: Request, db: Session = Depends(get_db)):
    prefs.set_many(db, {"ai_key": ""})
    return _section(request, db, "ai", note="اتصال قطع شد.")


# ---------- Backup ----------


@router.post("/app/settings/backup")
async def save_backup(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    p = prefs.get_all(db)
    prefs.set_many(
        db,
        {
            "backup_on": form.get("backup_on") == "on",
            "backup_time": _time_or(form.get("backup_time", ""), p["backup_time"]),
        },
    )
    return _section(request, db, "backup", note="ذخیره شد.")


@router.post("/app/settings/backup/now")
async def backup_now(request: Request, db: Session = Depends(get_db)):
    result = await run_in_threadpool(scheduler.run_backup, db)
    note = "پشتیبان ساخته شد و به تلگرام رفت." if result["telegram"] else "پشتیبان روی سرور ساخته شد."
    return _section(request, db, "backup", note=note)


@router.get("/app/settings/backup/download")
def download_backup(db: Session = Depends(get_db)):
    filename, content = backup.make_backup(db)
    return Response(
        content,
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
