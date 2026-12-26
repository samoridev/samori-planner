# SAMORI Daily Planner

A personal iPhone web app that plans a focused 10-hour day, sends reminders on time,
teaches Python with short exercises that run **inside the phone's browser**, and tracks
real progress toward an AI Engineer job.

It is built in public as a portfolio project: small, tested, documented, and deployed on
my own server at `samori.tech/app` for near-zero monthly cost.

> Status: **stages 1–5 live** (planner, reminders, Python practice, progress).
> Stage 6 (AI feedback) is next. See the roadmap below.

<p>
  <img src="docs/today.png" alt="Today: progress ring, current block, timeline" width="240">
  <img src="docs/exercise.png" alt="A Python exercise checked in the browser" width="240">
  <img src="docs/progress.png" alt="Weekly progress with targets and charts" width="240">
</p>

## What it does

- **Today.** The day is a timeline of time blocks (four by default: Python, portfolio,
  job search, freelance). Start, finish, skip or edit a block. Real start and end times
  are recorded. Each block has its own tasks: tick, star, or move one to tomorrow.
  A progress ring and a "now" card with a live countdown. One rest day a week (any days
  you pick).
- **Routines.** Daily repeating habits at a set time (exercise, planning tomorrow…),
  on chosen weekdays, each with an optional reminder.
- **Reminders.** Server-sent Web Push to the locked iPhone: block starts (with lead time),
  routines, a morning summary, an evening check-in and a Sunday weekly review. An optional
  copy goes to Telegram. The app icon badge shows what is left today.
- **Python practice.** A learning path in levels and topics. Each topic has a short lesson
  and three exercise types: *predict the output*, *Parsons* (put lines in order, with a
  distractor) and *write code*, checked by hidden tests. Hints, then the solution after two
  failed tries. Missed exercises come back for review (Leitner boxes: 1, 3, 7, 21 days).
  The next level unlocks at 60% of the previous one.
- **Progress.** Week, month and year views (Jalali months): real vs planned hours per
  kind of work, coding hours, finished blocks, solved exercises and success rate, streak,
  and weekly targets with "+1" counters (job applications, posts, messages, meetups).
- **Settings.** Every reminder and its time, routines, the default day template, rest
  days, weekly targets, practice goal and level, Telegram, and backups.
- **Backups.** Every night all data is exported to a gzipped JSON file, kept on the server
  (last 14) and sent to a private Telegram chat. A backup can be downloaded at any time.

## Why a web app (PWA) and not a native iOS app

I develop on Windows with no Mac. Options checked in December 2026:

| Option | Install on own iPhone | Server push | Alarm that rings in silent mode | Yearly cost |
|---|---|---|---|---|
| **PWA on Home Screen** (chosen) | Safari → Add to Home Screen | Web Push (iOS 16.4+, Declarative Web Push 18.4+) | No | $0 |
| Expo / React Native | Dev build on a device needs the paid Apple program without a Mac | Yes | Yes (AlarmKit, iOS 26+) | $99 |
| Native Swift | Needs Xcode (a Mac) | Yes | Yes (AlarmKit) | $99 + Mac |

Trade-offs accepted: no true alarm (repeating iPhone Clock alarms cover the fixed block
starts), a Focus mode must allow the app, and every reminder comes from the server.

## Architecture

```
iPhone (PWA, standalone, RTL Persian UI)
   │ HTTPS
   ▼
samori.tech ── Traefik (Coolify proxy) ──┬── /       static marketing site (separate project)
                                         └── /app    FastAPI (this repo, Docker)
                                                       ├── Jinja + HTMX pages (no JS build step)
                                                       ├── SQLAlchemy 2 + Alembic → PostgreSQL 18
                                                       ├── scheduler (asyncio, in-process, every 30 s)
                                                       │     ├── Web Push (VAPID, pywebpush)
                                                       │     ├── Telegram Bot API (optional copy)
                                                       │     └── nightly backup → disk + Telegram
                                                       └── OpenRouter, server-side key   (stage 6)

Python exercises run client-side in Pyodide (CPython compiled to WebAssembly) inside a
module Web Worker, with a 5-second limit. The server never executes submitted code.
```

```
app/
  main.py         app setup: migrations at start-up, security headers, routers, scheduler
  models.py       tables (days, blocks, tasks, routines, progress, push, job runs…)
  planner.py      day logic: template → day, block actions, tasks, routines, summary
  scheduler.py    which reminders are due now; deliver; nightly backup
  practice.py     content loader + spaced repetition + level unlocking
  stats.py        week / month / year periods and their numbers
  backup.py       export / restore all tables as JSON
  routes/         one file per tab: today, practice, progress, settings, system
  content/python/ the exercises (TOML), one file per topic
  migrations/     Alembic
  templates/, static/
scripts/          check_content, make_password_hash, make_vapid_keys
tests/            pytest: routes, planner, practice, progress, settings, scheduler, backup
```

### Decisions

- **Server-rendered pages (Jinja + HTMX).** No Node toolchain, so it stays light on an old
  PC. Almost all logic is Python. HTMX swaps one block or one task list at a time; every
  form also works as a plain POST.
- **PostgreSQL on the server, SQLite on the PC and in tests.** The models only use what both
  understand. A `UTCDateTime` type stores UTC and always returns aware datetimes. The test
  suite runs on both (see below).
- **The scheduler lives in the app.** One small loop instead of an extra service or an n8n
  workflow that runs every minute. A `job_runs` table makes every reminder fire once, even
  after a restart, and a 15-minute grace window drops reminders that are too late to help.
- **Exercises are data, not code.** One TOML file per topic, read with the standard library
  (`tomllib`). A script proves every exercise is correct before it ships.
- **Declarative Web Push payloads.** iOS 18.4+ can show them without waking the service
  worker. The service worker still renders them for other browsers, and never shows duplicates.
- **Own CSP for `/app` only.** It allows Pyodide from jsDelivr and `'wasm-unsafe-eval'`
  (not `'unsafe-eval'`), no inline scripts or styles (bar widths are CSS classes), and leaves
  the main site's stricter policy untouched. HTMX is vendored with `allowEval: false`.
- **Single-user auth.** A scrypt password hash (stdlib), a signed session cookie scoped
  to `/app`, `HttpOnly` + `Secure` + `SameSite=Lax`, an `Origin` check on every POST,
  and a delay after a failed login.
- **Telegram is connected in Settings, not in `.env`.** The token is checked with `getMe`,
  stored server-side, never sent back to the page and never included in backups.

### Persian RTL UI rule

Persian and Latin text never share a line. Code and English terms get their own LTR block.
Dates are shown in Jalali, with Gregorian on its own line below; the week starts on Saturday.
`scripts/check_content.py` fails if any Persian text in the exercises contains Latin letters.

## Writing exercises

`app/content/python/levels.toml` lists the levels. Each topic is a file named
`l<level>-<nn>-<name>.toml`:

```toml
id = "variables"
level = 1
order = 1
title = "…"          # Persian
summary = "…"
lesson = '''
Persian paragraphs, "> " notes, and fenced code blocks.
'''

[[exercise]]
id = "variables-code"
kind = "code"         # or "predict" (code, options, answer) / "parsons" (lines, distractors)
title = "…"
prompt = '''…'''
starter = '''…'''
solution = '''…'''
hints = ["…", "…"]
explain = '''…'''
[[exercise.check]]
label = "…"           # shown to the learner
expr = 'message == "Mina finished 4 tasks today."'   # _out is everything printed
```

Then check all of it (predict answers really print, Parsons lines in order pass, every
solution passes and every starter fails):

```bash
.venv/Scripts/python -m scripts.check_content
```

## Roadmap

1. **Foundation**: installable PWA, login, test push to a locked iPhone, Pyodide check ✅
2. **Daily planner**: default blocks, rest day, tasks, done/skipped, PostgreSQL, nightly backup ✅
3. **Reminders**: block starts, routines, morning summary, evening check-in, Sunday review; Web Push + Telegram; badge ✅
4. **Python practice**: levels 1–2 (36 exercises in 12 topics) with spaced-repetition review ✅;
   levels 3–5 (LLM APIs, databases, RAG and agents) and *find-the-bug* exercises to come
5. **Progress**: week / month / year, targets, streaks, planned vs actual hours ✅; 90-day checkpoint to come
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

With no `DATABASE_URL`, data goes to `data/app.sqlite3`. Migrations run on start-up.
After changing `app/models.py`, make a migration:

```bash
.venv/Scripts/python -m alembic revision --autogenerate -m "what changed"
```

Tests (SQLite by default; set `TEST_DATABASE_URL` to an empty throwaway PostgreSQL database
to run the same suite on PostgreSQL — it is wiped before every test):

```bash
.venv/Scripts/python -m pytest -q
```

## Deploy

On the VPS, `/opt/samori-app/` holds `.env` (secrets, mode 600), a read-only GitHub deploy
key and `src/` (this repo). `deploy/deploy.sh` pulls `main`, rebuilds the image and waits for
the health check. `deploy/docker-compose.yml` adds the Traefik route for `/app` and a
PostgreSQL 18 container that is only reachable on an internal Docker network.

```bash
ssh MyVPS /opt/samori-app/src/deploy/deploy.sh
```

## Security notes

- Secrets live only in `.env` on the server, never in git (`.env.example` lists the names).
- Containers run with memory limits; the app runs as a non-root user.
- The database has no published port and no route to the internet.
- Push subscriptions only accept `https://` endpoints. Expired ones are removed on 404/410.
