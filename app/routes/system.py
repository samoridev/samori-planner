"""Login, PWA files, health check and push notifications."""

import asyncio
import time
from collections import deque

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request, status
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import config, push, scheduler
from app.auth import require_api_login, verify_password
from app.db import SessionLocal, get_db
from app.web import BASE_DIR, render

router = APIRouter()
STATIC_DIR = BASE_DIR / "static"

# Wrong passwords of the last ten minutes, as (when, who). Kept in memory and bounded.
# One visitor gets 5; everyone together gets 60, because the visitor's address comes from
# a header (Cloudflare's) that someone who finds the server itself could make up.
LOGIN_WINDOW = 10 * 60
TRIES_PER_VISITOR = 5
TRIES_TOGETHER = 60
wrong_logins: deque[tuple[float, str]] = deque(maxlen=500)


def _visitor(request: Request) -> str:
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")


def _too_many_tries(visitor: str) -> bool:
    limit = time.monotonic() - LOGIN_WINDOW
    while wrong_logins and wrong_logins[0][0] < limit:
        wrong_logins.popleft()
    mine = sum(1 for _, who in wrong_logins if who == visitor)
    return mine >= TRIES_PER_VISITOR or len(wrong_logins) >= TRIES_TOGETHER


@router.get("/app", include_in_schema=False)
def app_root():
    return RedirectResponse("/app/", status_code=status.HTTP_308_PERMANENT_REDIRECT)


@router.get("/app/login")
def login_page(request: Request):
    return render(request, "login.html", {"error": ""})


@router.post("/app/login")
async def login(request: Request, password: str = Form(...)):
    visitor = _visitor(request)
    if _too_many_tries(visitor):
        text = "چند بار رمز اشتباه وارد شد. ده دقیقه صبر کن و دوباره امتحان کن."
        return render(request, "login.html", {"error": text}, status_code=status.HTTP_429_TOO_MANY_REQUESTS)
    stored = config.settings.password_hash
    # In a thread: checking a password is slow on purpose, and must not hold up the other pages.
    if stored and await run_in_threadpool(verify_password, password, stored):
        request.session.clear()
        request.session["auth"] = True
        return RedirectResponse("/app/", status_code=status.HTTP_303_SEE_OTHER)
    wrong_logins.append((time.monotonic(), visitor))
    await asyncio.sleep(1)  # slows down password guessing
    return render(request, "login.html", {"error": "رمز درست نیست."}, status_code=status.HTTP_401_UNAUTHORIZED)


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
    # The version inside makes the phone fetch the no-internet page again after every update.
    code = (STATIC_DIR / "sw.js").read_text(encoding="utf-8").replace("__VERSION__", config.settings.version)
    return Response(code, media_type="text/javascript", headers={"Cache-Control": "private, no-cache"})


@router.get("/app/offline", include_in_schema=False)
def offline_page(request: Request):
    """Kept on the phone by the service worker and shown when a page cannot be reached. Holds no data."""
    return render(request, "offline.html", {"fixed_scene": "plain"})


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
