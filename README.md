# SAMORI Daily Planner

A personal iPhone web app that plans a focused 10-hour day, sends reminders on time,
gives short daily Python exercises that run **inside the phone's browser**, and tracks
real progress toward an AI Engineer job.

It is built in public as a portfolio project: small, documented, and deployed on my
own server at `samori.tech/app` for near-zero monthly cost.

> Status: **Stage 1 of 6** (foundation + platform checks). See the roadmap below.

## Why a web app (PWA) and not a native iOS app

I develop on Windows with no Mac. Options checked in December 2026:

| Option | Install on own iPhone | Server push | Alarm that rings in silent mode | Yearly cost |
|---|---|---|---|---|
| **PWA on Home Screen** (chosen) | Safari → Add to Home Screen | Web Push (iOS 16.4+, Declarative Web Push 18.4+) | No | $0 |
| Expo / React Native | Dev build on a device needs the paid Apple program without a Mac | Yes | Yes (AlarmKit, iOS 26+) | $99 |
| Native Swift | Needs Xcode (a Mac) | Yes | Yes (AlarmKit) | $99 + Mac |

Trade-offs accepted: no true alarm (repeating iPhone Clock alarms cover the fixed block
starts), every reminder comes from the server, and Telegram is a second reminder channel.

## Architecture

```
iPhone (PWA, standalone, RTL Persian UI)
   │ HTTPS
   ▼
samori.tech ── Traefik (Coolify proxy) ──┬── /       static marketing site (separate project)
                                         └── /app    FastAPI (this repo, Docker)
                                                       ├── Jinja + HTMX pages (no JS build step)
                                                       ├── Web Push (VAPID, pywebpush)
                                                       ├── scheduler → Web Push + Telegram   (stage 3)
                                                       ├── PostgreSQL                        (stage 2)
                                                       └── OpenRouter, server-side key       (stage 6)

Python exercises run client-side in Pyodide (Python 3.14 compiled to WebAssembly) inside
a Web Worker, with a hard time limit. The server never executes submitted code.
```

### Decisions

- **Server-rendered pages (Jinja + HTMX).** No Node toolchain, so it stays light on an old PC.
  Almost all logic is Python, and it is fast enough on a phone.
- **Data on the server, not the phone.** It survives a phone change and is readable from the desktop.
- **Declarative Web Push payloads.** iOS 18.4+ can show them without waking the service worker.
  The service worker still renders them for other browsers, and never shows duplicates.
- **Own CSP for `/app` only.** It allows Pyodide from jsDelivr and `'wasm-unsafe-eval'`
  (not `'unsafe-eval'`), and leaves the main site's stricter policy untouched.
- **Single-user auth.** A scrypt password hash (stdlib), a signed session cookie scoped
  to `/app`, `HttpOnly` + `Secure` + `SameSite=Lax`, and a delay after a failed login.
- **Persian RTL UI rule.** Persian and Latin text never share a line; code and English terms
  get their own LTR block. Dates are shown in Jalali, with Gregorian below.

## Roadmap

1. **Foundation**: installable PWA, login, test push to a locked iPhone, Pyodide check ✅ in progress
2. **Daily planner**: four default time blocks, rest day, tasks, done/skipped, PostgreSQL, nightly backup to Telegram
3. **Reminders**: block starts, morning summary with top 3 tasks, evening check-in, Sunday review; Web Push + Telegram; app icon badge
4. **Python practice**: real automation data (Telegram posts, API JSON); write-code, Parsons
   (reorder lines), predict-the-output and find-the-bug exercises; hidden tests; spaced-repetition review
5. **Progress**: weekly targets, streaks, planned vs actual hours, job-application pipeline, 7-day and 4-week charts, 90-day checkpoint
6. **AI feedback**: OpenRouter with a cheap model, cached, with a daily cap and cost logging, plus an
   **eval suite** that scores the feedback on a fixed set of submissions

## Run locally (Windows, no Docker)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
cp .env.example .env
.venv/Scripts/python -m scripts.make_vapid_keys      # paste into .env
.venv/Scripts/python -m scripts.make_password_hash   # paste into .env
.venv/Scripts/python -m uvicorn app.main:app --env-file .env --reload
# open http://localhost:8000/app/
```

Tests:

```bash
.venv/Scripts/python -m pytest -q
```

## Deploy

On the VPS, `/opt/samori-app/` holds `.env` (secrets), a read-only GitHub deploy key and
`src/` (this repo). `deploy/deploy.sh` pulls `main`, rebuilds the image and waits for the
health check. See `deploy/docker-compose.yml` for the Traefik route.

## Security notes

- Secrets live only in `.env` on the server, never in git (`.env.example` lists the names).
- The container runs as a non-root user with a 256 MB memory limit.
- Push subscriptions only accept `https://` endpoints. Expired ones are removed on 404/410.
