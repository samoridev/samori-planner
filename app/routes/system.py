"""Login, PWA files, health check and push notifications."""

import asyncio

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import config, push, scheduler
from app.auth import require_api_login, verify_password
from app.db import SessionLocal, get_db
from app.web import BASE_DIR, render

router = APIRouter()
STATIC_DIR = BASE_DIR / "static"


@router.get("/app", include_in_schema=False)
def app_root():
    return RedirectResponse("/app/", status_code=status.HTTP_308_PERMANENT_REDIRECT)


@router.get("/app/login")
def login_page(request: Request):
    return render(request, "login.html", {"error": False})


@router.post("/app/login")
async def login(request: Request, password: str = Form(...)):
    stored = config.settings.password_hash
    if stored and verify_password(password, stored):
        request.session.clear()
        request.session["auth"] = True
        return RedirectResponse("/app/", status_code=status.HTTP_303_SEE_OTHER)
    await asyncio.sleep(1)  # slows down password guessing
    return render(request, "login.html", {"error": True}, status_code=status.HTTP_401_UNAUTHORIZED)


@router.post("/app/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/app/login", status_code=status.HTTP_303_SEE_OTHER)


# ---------- PWA files (they must live at /app/ to control the whole app) ----------


@router.get("/app/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@router.get("/app/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@router.get("/app/health")
def health():
    return {"status": "ok", "version": config.settings.version}


# ---------- Push notifications ----------


class PushKeys(BaseModel):
    p256dh: str = Field(max_length=255)
    auth: str = Field(max_length=255)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(pattern=r"^https://", max_length=2000)
    keys: PushKeys


class PushSeenIn(BaseModel):
    endpoint: str = Field(pattern=r"^https://", max_length=2000)


class TestPushRequest(BaseModel):
    delay_seconds: int = Field(default=10, ge=0, le=120)


@router.post("/app/push/subscribe", dependencies=[Depends(require_api_login)])
def push_subscribe(sub: PushSubscriptionIn, db: Session = Depends(get_db)):
    push.save_subscription(db, sub.endpoint, sub.keys.p256dh, sub.keys.auth)
    return {"saved": True}


@router.post("/app/push/seen", dependencies=[Depends(require_api_login)])
def push_seen(body: PushSeenIn, db: Session = Depends(get_db)):
    """The app was opened on this phone: clear its badge count."""
    return {"cleared": push.mark_seen(db, body.endpoint)}


def _send_test() -> None:
    with SessionLocal() as db:
        scheduler.deliver(db, "اعلان آزمایشی", "اعلان‌ها درست کار می‌کنند.", "/app/")


async def _send_test_later(delay: int) -> None:
    await asyncio.sleep(delay)
    await run_in_threadpool(_send_test)


@router.post("/app/push/test", dependencies=[Depends(require_api_login)])
def push_test(body: TestPushRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    if not push.count(db):
        return {"scheduled": False, "reason": "no_subscription"}
    background.add_task(_send_test_later, body.delay_seconds)
    return {"scheduled": True, "delay_seconds": body.delay_seconds}
