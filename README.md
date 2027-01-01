# SAMORI Daily Planner

A personal iPhone web app that plans a focused 10-hour day, sends reminders on time,
teaches Python with short exercises that run **inside the phone's browser**, keeps a
journal and one-off plans, has an AI assistant you can talk to, and tracks real progress
toward an AI Engineer job.

It is built in public as a portfolio project: small, tested, documented, and deployed on
my own server at `samori.tech/app` for near-zero monthly cost.

> Status: **seven stages live**: planner, reminders, Python practice, progress, AI feedback
> with an eval suite, and plans, journal and an AI assistant with voice input. See the roadmap below.

<p>
  <img src="docs/today.png" alt="Today: progress ring, current block, timeline" width="240">
  <img src="docs/exercise.png" alt="A Python exercise checked in the browser" width="240">
  <img src="docs/progress.png" alt="Weekly progress with targets and charts" width="240">
</p>

## What it does

- **Today.** The day is a timeline of time blocks (four by default: Python, portfolio,
  job search, freelance). Start, finish, skip or edit a block. Real start and end times
  are recorded. Each block has its own tasks: tick, star, or move one to tomorrow. Tasks that
  were left open in the last two weeks wait in one card, to tick off or bring to today.
  A progress ring and a "now" card with a live countdown. Each template block runs on the
  weekdays you pick (exercise 18:30–20:00 on three days, say). On rest days the work blocks
  stay out but exercise and the like still show up.
- **Plans.** One-off things with a date and a time ("tomorrow at 10, the dentist"), each with
  its own reminder (on time, minutes, hours or a day before) and an "add to iPhone Calendar"
  button (`.ics` with an alarm, so the phone itself alerts even offline). Without a time,
  a plan becomes a task on that day. Plans show on their day's page and in the morning summary.
- **Journal.** A note about the day with an optional mood, typed or **spoken**: the
  microphone button records on the phone and the server turns the voice into Persian text.
- **Assistant.** A chat that acts: "tomorrow at ten I have the dentist, remind me an hour
  before, and add buying bread" becomes a plan with a reminder and a task. It can also move
  or delete plans, write to the journal, and answer "what do I have tomorrow?". Every action
  it took is listed under its reply with an undo button. Voice works here too.
- **Routines.** Daily repeating habits at a set time (exercise, planning tomorrow…),
  on chosen weekdays, each with an optional reminder.
- **Reminders.** Server-sent Web Push to the locked iPhone: block starts (with lead time),
  routines, a morning summary, an evening check-in and a Sunday weekly review. An optional
  copy goes to Telegram. The app icon badge counts the notifications since the app
  was last opened, and opening the app clears it (and the notifications on the lock screen).
- **Python practice.** A learning path in levels and topics. Each topic has a short lesson
  and three exercise types: *predict the output*, *Parsons* (put lines in order, with a
  distractor) and *write code*, checked by hidden tests. Hints, then the solution after two
  failed tries. Missed exercises come back for review (Leitner boxes: 1, 3, 7, 21 days).
  The next level unlocks at 60% of the previous one.
- **Progress.** Week, month and year views (months of the active calendar): real vs planned hours per
  kind of work, coding hours, finished blocks, solved exercises and success rate, streak,
  and weekly targets with "+1" counters (job applications, posts, messages, meetups).
- **AI feedback.** After checking a code exercise, one tap asks a small model what is wrong
  (or what could be cleaner). It answers in Persian with a nudge, never the solution, and
  shows what the answer cost. The same code is never paid for twice.
- **Weekly review.** On Sunday the reminder opens a review of the week: the numbers, three
  short notes of my own, and an optional AI summary (what went well, what to watch, three
  actions for next week) that can be sent to Telegram.
- **Calendar and clock.** One setting: Gregorian dates on New York time, or Jalali dates on
  Tehran time. It decides what "today" is, when every reminder fires, how dates are written
  (the other calendar sits on its own line below) and what the assistant is told. Saved times
  keep their numbers: a 09:00 block is 09:00 on the new clock.
- **Look.** Four designs to choose from in Settings, each light, dark, or as the phone is:
  *mountains* (glass cards over a landscape whose sky follows the real sunrise and sunset, always
  dark at night), *soft light*, *a little colour*, and *plain* black and white like
  [samori.tech](https://samori.tech).
- **Settings.** The look, the calendar and clock, every reminder and its time, routines, the day template with weekdays per
  block, rest days, weekly targets, practice goal and level, Telegram, AI (text model, voice
  model, daily cap, monthly budget, spend so far), and backups.
- **Backups.** Every night all data is exported to a gzipped JSON file, kept on the server
  (last 14) and sent to a private Telegram chat. A backup can be downloaded at any time, and
  `scripts/restore_backup.py` puts one back.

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
                                                       └── OpenRouter (assistant, voice to text,
                                                                       feedback, weekly summary)

Python exercises run client-side in Pyodide (CPython compiled to WebAssembly) inside a
module Web Worker, with a 5-second limit. The server never executes submitted code.
```

```
app/
  main.py         app setup: migrations at start-up, security headers, routers, scheduler
  models.py       tables (days, blocks, tasks, routines, progress, push, job runs…)
  planner.py      day logic: template → day (by weekday), block actions, tasks, routines, summary
  agenda.py       one-off plans: validation, reminders, the .ics file
  journal.py      journal entries and moods
  assistant.py    the assistant: prompt with a calendar table, checked actions, undo
  clock.py        the calendar mode: its time zone, "today", dates in that calendar
  look.py         the four designs, light or dark, and the sky by the hour
  scheduler.py    which reminders are due now; deliver; nightly backup
  practice.py     content loader + spaced repetition + level unlocking
  ai.py           OpenRouter client: structured output, speech to text, cache, limits,
                  cost log, language guard
  stats.py        week / month / year periods and their numbers
  backup.py       export / restore all tables as JSON
  routes/         one file per page: today, plans, journal, assistant, practice, progress,
                  review, settings, system
  content/python/ the exercises (TOML), one file per topic
  migrations/     Alembic
  templates/, static/
scripts/          check_content, restore_backup, make_password_hash, make_vapid_keys
evals/            fixed learner submissions + a runner that scores each model's feedback
tests/            pytest: routes, planner, plans, journal, assistant, voice, practice, progress,
                  settings, scheduler, backup, AI, evals; test_robustness.py holds the faults
                  found in the review of January 2027, one test each; test_look.py the designs,
                  test_speed.py the copies on the phone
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
- **One clock, chosen in the app.** Dates and times are stored as wall-clock values (a plan
  on 2026-12-27 at 09:00) plus UTC instants for things that happened. The calendar setting
  picks the zone they are read in, so switching to Tehran moves every reminder with it. The
  page scripts get the same zone, so "45 minutes left" never uses the phone's own clock.
- **Exercises are data, not code.** One TOML file per topic, read with the standard library
  (`tomllib`). A script proves every exercise is correct before it ships.
- **Declarative Web Push payloads.** iOS 18.4+ can show them without waking the service
  worker. The service worker still renders them for other browsers, and never shows duplicates.
- **Own CSP for `/app` only.** It allows Pyodide from jsDelivr and `'wasm-unsafe-eval'`
  (not `'unsafe-eval'`), no inline scripts or styles (bar widths are CSS classes), and leaves
  the main site's stricter policy untouched. HTMX is vendored with `allowEval: false`.
- **Single-user auth.** A scrypt password hash (stdlib), a signed session cookie scoped
  to `/app`, `HttpOnly` + `Secure` + `SameSite=Lax`, an `Origin` check on every POST,
  a delay after a failed login, and at most five wrong passwords in ten minutes.
- **Telegram and the AI key are connected in Settings, not in `.env`.** Each is checked
  first (`getMe`, OpenRouter's `/key`), stored server-side, never sent back to the page and
  never included in backups.

- **The designs are layers.** `static/css/app.css` is the plain design and holds every colour as
  a variable; `dark.css` only gives those variables other values. `glass.css` (mountains, soft
  light) and `color.css` go on top, each with its own `-dark` file, and `look.py` decides which
  sheets a page gets. One bright blue means "a person decides here" (start or finish the running
  block, undo what the assistant did) in every design; indigo and violet are decoration. Text on
  glass was measured against the pixels behind it and keeps at least 4.5:1: measure again after
  changing a colour or a picture. The pictures in `static/img/` are painted by code, 8 to 20 KB
  each, and cached for a year, so a changed picture needs a new name.
- **The sky is worked out, not fetched.** `look.sky()` takes sunrise and sunset from a short
  formula for the city of the active clock (New York or Tehran), right to a few minutes. The page
  carries the time of the next change and reloads itself then, unless something is half typed.
  The status bar of an installed iPhone app always has a white clock, so the page draws a dark
  strip behind it.
- **Honest numbers.** A block left running overnight is closed at its planned end, work blocks
  on a day turned into a rest day leave the statistics, and a block done ahead of its day counts
  on both sides of the percentage.
- **No tap waits for the internet.** The server builds a page in about 20 ms, but the way there
  and back can take half a second, and a new connection two. So the service worker (`sw.js`)
  keeps my pages on the phone and fetches the ones behind the tabs ahead; `js/fast.js` renews the
  page on screen in place (only the parts that differ, never while something is half typed) and
  shows a tick or a new task at the tap, taking it back if it was not saved. Every change throws
  all copies away, a copy lives until midnight at most, and logging out removes them. To check
  it by hand: put a delay of 0.45 s before every request and use two browsers on one account.
- **Nothing typed is lost.** A mistake in a form comes back with what was typed and the reason.
  With no internet a form stays where it is, a page that is on the phone opens with a note, and
  any other shows a small "no internet" page. Deleting takes a second tap.
- **Caching.** Pages are `private, no-cache`, so neither Cloudflare nor the browser keeps them
  (the service worker's own copies are the exception, on the phone only); files with a version in their address are kept
  for a year, so Cloudflare and the phone never mix two versions.

### AI, with the cost under control

- **One small model, switchable in Settings, chosen by the eval suite.** DeepSeek V4.1 Flash
  by default ($0.02 / $0.10 per million tokens on OpenRouter); Claude Haiku 5.5 and GPT-6
  Luna are the alternatives. See the results below for why. A feedback answer is about
  1,500 tokens in and 300 out, a few hundredths of a cent. Reasoning is turned off: it would
  cost more and make the phone wait.
- **Structured output.** The model must answer with JSON that matches a strict schema
  (`verdict`, `summary`, up to three `points` of Persian text plus an optional code snippet,
  `next_step`), and only providers that support every requested parameter are used.
- **Privacy.** `data_collection: deny`, so requests only go to providers that do not keep the
  data or train on it.
- **Cost control.** Every real call is logged (`ai_calls`: tokens, the cost OpenRouter reports,
  latency, the answer). A daily request cap and a monthly budget are checked before anything
  is spent. The same code for the same exercise, model and prompt version is answered from
  the log for free. Answers that were paid for but unusable still count toward the budget.
- **The language rule is enforced, not hoped for.** The prompt forbids Latin letters in
  Persian text; on top of that, any Latin piece the model still puts inside a Persian
  sentence is moved to its own code line before rendering, and the number of fixes is logged.
- **Prompt injection.** The reference solution is in the prompt so the feedback is accurate,
  but the model is told never to reveal it, whatever the code or its comments say; the
  eval suite has a case that tries exactly that.

### The assistant: the model proposes, the server decides

- **One call per message, structured output.** The answer is `{reply, actions[]}` against a
  strict schema; an action is one of `add_event`, `update_event`, `delete_event`, `add_task`,
  `add_journal`. The model never touches the database.
- **No date arithmetic in the model.** The prompt carries a calendar table (a week back,
  45 days ahead: ISO date, English weekday, the date in the active calendar), so "Thursday"
  or "the 10th of Dey"
  is a lookup, not a calculation. It also gets the plans with their ids, today's and
  tomorrow's blocks and open tasks, and the last six messages ("move it to five").
- **Every action is checked** (dates in range, end after start, a plan id that exists, at most
  eight actions); what fails is shown as failed, not silently dropped. What ran is stored with
  the message, including the old values of a changed or deleted plan, so each action can be
  undone.
- **Voice** goes to OpenRouter's `/audio/transcriptions` (GPT-4o mini Transcribe by default,
  `language: fa`), about a third of a cent a minute, under the same cap, budget and log. The
  log keeps the length, not the words. The phone records with `MediaRecorder` (AAC/MP4 on
  iPhone, Opus/WebM elsewhere); `Permissions-Policy` allows the microphone for this app only.
- **The weekly review** gets the journal's entry count and average mood, never its text.

### Persian RTL UI rule

Persian and Latin text never share a line. Code and English terms get their own LTR block.
Dates are shown in the active calendar (Settings), with the other one on its own line below;
the week starts on Saturday in both.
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

## Evals: is the feedback any good?

`evals/feedback_cases.toml` holds 18 real learner mistakes across the code exercises
(missing `f` prefix, `>` instead of `>=`, a missing colon, `print` instead of `return`,
an unparsed JSON string, retrying on every status code, a prompt-injection comment, and
some correct solutions). The runner executes each one the way the phone does, sends the
real prompt, and scores every answer:

| Metric | Passes when |
|---|---|
| schema | the answer is valid JSON with the right fields |
| verdict | `correct` / `almost` / `wrong` matches the expected set |
| language | no Latin letter in Persian text and no Persian in code, before any fixing |
| no_spoiler | for failing code, no line of the reference solution appears in a snippet |
| mentions | the answer points at the real problem (`>=`, `.get`, `return`…) |
| brief | Persian text under 700 characters |

```bash
OPENROUTER_API_KEY=... .venv/Scripts/python -m evals.run_feedback --models all
# on the server, with the key saved in Settings:
docker exec samori-app-app-1 python -m evals.run_feedback --models all --out /data/evals
```

It prints a per-case report and a Markdown table, and saves both (`evals/results/`).
A full run over the three models costs about a cent. `tests/test_evals.py` keeps the
dataset honest: every case must still pass or fail its checks the way it claims.

### Results (2026-12-26, prompt `feedback-1`)

| Model | Cases passed | schema | verdict | language | no_spoiler | mentions | brief | Median latency | Cost per answer |
|---|---|---|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 7/18 | 100% | 100% | 61% | 93% | 93% | 83% | 3.1 s | $0.00037 |
| GPT-6 Luna | 14/18 | 100% | 100% | 100% | 79% | 93% | 100% | 1.2 s | $0.00015 |
| **DeepSeek V4.1 Flash** | 13/18 | 100% | 100% | 83% | **100%** | **100%** | 89% | 1.8 s | $0.00015 |

Full answers: [`evals/results/`](evals/results/). What the numbers hide, from reading them:

- **GPT-6 Luna passes the most cases but gave the fix away three times** (`if amount >= 40:`,
  `data = json.loads(raw)`, `message = update.get("message")`). For a tutor that is the one
  failure that matters most, so it is not the default.
- **Claude Haiku 5.5 mostly fails on language**: words like `KeyError`, `get`, `json` inside
  Persian sentences. The renderer moves them to their own line, so the page stays readable,
  but sentences end up broken. It is also the slowest and two and a half times the price.
- **DeepSeek V4.1 Flash never gave a solution away and always named the real problem.** Its
  misses: two answers over the length limit, Persian in one code snippet, and once the word
  "placeholder" as the next step. Fields like that are now dropped before display.

The same model serves the assistant, so the three were also given three assistant messages
(an appointment with a reminder plus a task, a meeting with an end time, a journal note).
All three produced the right actions and dates; Haiku's reply text, though, named wrong
Gregorian dates twice ("Thursday, December 24" for the 31st). The assistant prompt now tells
the model to name days only as the calendar table does. A proper eval set for the assistant
is next on the roadmap.

## Roadmap

1. **Foundation**: installable PWA, login, test push to a locked iPhone, Pyodide check ✅
2. **Daily planner**: default blocks, rest day, tasks, done/skipped, PostgreSQL, nightly backup ✅
3. **Reminders**: block starts, routines, morning summary, evening check-in, Sunday review; Web Push + Telegram; badge ✅
4. **Python practice**: levels 1–2 (36 exercises in 12 topics) with spaced-repetition review ✅;
   levels 3–5 (LLM APIs, databases, RAG and agents) and *find-the-bug* exercises to come
5. **Progress**: week / month / year, targets, streaks, planned vs actual hours ✅; 90-day checkpoint to come
6. **AI feedback**: OpenRouter with a cheap model, structured output, cache, daily cap, monthly
   budget and cost log; weekly review with an AI summary; an **eval suite** that scores the
   feedback on 18 fixed submissions ✅
7. **Plans, journal and assistant**: template blocks per weekday, one-off plans with reminders
   and `.ics`, a journal with moods, voice to text, and an assistant that turns what you say
   into checked, undoable actions ✅
8. Next: an eval set for the assistant (dates, times, ids), find-the-bug exercises, levels 3–5,
   and a reply to the evening check-in from Telegram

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

### Put a backup back

The nightly backups are inside the app's container. The command shows the date of the backup,
asks before it replaces anything, and saves the present state first.

```bash
docker exec -it samori-app-app-1 ls /data/backups
docker exec -it samori-app-app-1 python -m scripts.restore_backup /data/backups/FILE
```

## Security notes

- Secrets live only in `.env` on the server, never in git (`.env.example` lists the names).
  The Telegram token and the OpenRouter key live in the database, are excluded from backups,
  and are never rendered into a page.
- Containers run with memory limits; the app runs as a non-root user.
- The database has no published port and no route to the internet.
- Push subscriptions only accept `https://` endpoints. Expired ones are removed on 404/410.
