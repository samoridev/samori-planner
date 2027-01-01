"""SAMORI daily planner: web app served at https://samori.tech/app/"""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime, time, timedelta
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import clock, config, db, look, planner, push, scheduler
from app.routes import assistant, journal, plans, practice, progress, review, settings_page, system, today
from app.web import BASE_DIR

STATIC_DIR = BASE_DIR / "static"
PYODIDE_CDN = "https://cdn.jsdelivr.net"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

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
    # The microphone is allowed for this app only: voice notes in the journal and the assistant.
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=(), payment=(), usb=()",
}
if config.settings.cookie_secure:  # production: HTTPS only, same rule as the main site
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"




def cache_rule(request: Request) -> str:
    """Files with a version in their address (or a name that never changes) may be kept; pages may not.

    Pages hold my own data, so neither Cloudflare nor the browser may keep a copy.
    """
    path = request.url.path
    if not path.startswith("/app/static/"):
        return "private, no-cache"
    if config.settings.version == "dev":
        return "no-cache"
    if "v" in request.query_params or path.startswith(("/app/static/fonts/", "/app/static/icons/", "/app/static/img/")):
        return "public, max-age=31536000, immutable"
    return "public, max-age=3600"


def good_until() -> str:
    """Midnight on the app's clock, in milliseconds: how long the phone may show its copy of a page (sw.js)."""
    tomorrow = datetime.combine(clock.today() + timedelta(days=1), time.min, tzinfo=clock.tz())
    return str(int(tomorrow.timestamp() * 1000))


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = config.settings
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db.init_engine(settings.database_url)
    db.run_migrations()
    with db.SessionLocal() as session:
        planner.seed_defaults(session)
        push.import_legacy_file(session, settings.data_dir)
        clock.load(session)  # Gregorian on New York time, or Jalali on Tehran time
        look.load(session)  # the design, and light, dark or as the phone is
    system.wrong_logins.clear()
    task = asyncio.create_task(scheduler.loop()) if settings.scheduler_enabled else None
    yield
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def security(request: Request, call_next):
    # Refuse form posts that come from another website (on top of the SameSite cookie).
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and origin != "null":
            own = f"{request.url.scheme}://{request.url.netloc}"
            public = "{0.scheme}://{0.netloc}".format(urlsplit(config.settings.public_url))
            if origin not in (own, public):
                return PlainTextResponse("Cross-site request refused", status_code=403)
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if response.status_code < 400:
        response.headers.setdefault("Cache-Control", cache_rule(request))
    if response.status_code == 200 and response.headers.get("content-type", "").startswith("text/html"):
        response.headers["X-Good-Until"] = good_until()
    return response


app.add_middleware(
    SessionMiddleware,
    secret_key=config.settings.secret_key,
    session_cookie="samori_app",
    max_age=60 * 60 * 24 * 90,  # stay logged in for 90 days
    path="/app",
    same_site="lax",
    https_only=config.settings.cookie_secure,
)

app.mount("/app/static", StaticFiles(directory=STATIC_DIR), name="static")
for module in (system, today, plans, journal, assistant, practice, progress, review, settings_page):
    app.include_router(module.router)
