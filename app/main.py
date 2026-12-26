"""SAMORI daily planner: web app served at https://samori.tech/app/"""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Form, Request, status
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

from app import push
from app.auth import require_api_login, require_page_login, verify_password
from app.config import settings
from app.dates import fa_digits, gregorian_label, jalali_label

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
PYODIDE_CDN = "https://cdn.jsdelivr.net"

logging.basicConfig(level=logging.INFO)

# This page's own security rules. They are separate from the main site's rules,
# because the main site's rules would block the in-browser Python engine.
CSP = "; ".join(
    [
        "default-src 'self'",
        f"script-src 'self' {PYODIDE_CDN} 'wasm-unsafe-eval'",
        "worker-src 'self'",
        f"connect-src 'self' {PYODIDE_CDN}",
        "img-src 'self' data:",
        "style-src 'self'",
        "font-src 'self'",
        "manifest-src 'self'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "object-src 'none'",
    ]
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}
if settings.cookie_secure:  # production: HTTPS only, same rule as the main site
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="samori_app",
    max_age=60 * 60 * 24 * 90,  # stay logged in for 90 days
    path="/app",
    same_site="lax",
    https_only=settings.cookie_secure,
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


app.mount("/app/static", StaticFiles(directory=STATIC_DIR), name="static")

templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.filters["fa"] = fa_digits
templates.env.globals["version"] = settings.version


# ---------- Pages ----------


@app.get("/app", include_in_schema=False)
def app_root():
    return RedirectResponse("/app/", status_code=status.HTTP_308_PERMANENT_REDIRECT)


@app.get("/app/", dependencies=[Depends(require_page_login)])
def home(request: Request):
    now = datetime.now(settings.timezone)
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "jalali": jalali_label(now),
            "gregorian": gregorian_label(now),
            "vapid_public_key": settings.vapid_public_key,
        },
    )


@app.get("/app/login")
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": False})


@app.post("/app/login")
async def login(request: Request, password: str = Form(...)):
    if settings.password_hash and verify_password(password, settings.password_hash):
        request.session.clear()
        request.session["auth"] = True
        return RedirectResponse("/app/", status_code=status.HTTP_303_SEE_OTHER)
    await asyncio.sleep(1)  # slows down password guessing
    return templates.TemplateResponse(
        request, "login.html", {"error": True}, status_code=status.HTTP_401_UNAUTHORIZED
    )


@app.post("/app/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/app/login", status_code=status.HTTP_303_SEE_OTHER)


# ---------- PWA files (must live at /app/ so they control the whole app) ----------


@app.get("/app/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/app/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/app/health")
def health():
    return {"status": "ok", "version": settings.version}


# ---------- Push notifications ----------


class PushKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscription(BaseModel):
    endpoint: str = Field(pattern=r"^https://")
    keys: PushKeys


class TestPushRequest(BaseModel):
    delay_seconds: int = Field(default=10, ge=0, le=120)


@app.post("/app/push/subscribe", dependencies=[Depends(require_api_login)])
def push_subscribe(sub: PushSubscription):
    push.add_subscription(sub.model_dump())
    return {"saved": True}


async def _send_test_later(delay: int) -> None:
    await asyncio.sleep(delay)
    await run_in_threadpool(
        push.send_to_all,
        "اعلان آزمایشی",
        "اعلان‌ها درست کار می‌کنند.",
    )


@app.post("/app/push/test", dependencies=[Depends(require_api_login)])
def push_test(body: TestPushRequest, background: BackgroundTasks):
    if not push.load_subscriptions():
        return {"scheduled": False, "reason": "no_subscription"}
    background.add_task(_send_test_later, body.delay_seconds)
    return {"scheduled": True, "delay_seconds": body.delay_seconds}
