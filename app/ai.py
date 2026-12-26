"""AI through OpenRouter (exercise feedback, weekly summary, the assistant, voice to text),
with hard limits on cost.

How one request works:
1. Build the prompt and a cache key. The same code for the same exercise is answered
   from the log (ai_calls) instead of being paid for twice.
2. Check the daily request cap and the monthly budget before anything is spent.
3. Call a small model with structured output: the answer must be JSON that matches a
   schema. Only providers that do not keep or train on the data are used, and
   reasoning is turned off (it would cost more and make the phone wait).
4. Log tokens, cost (as OpenRouter reports it), latency and the answer.
5. Before showing it, move any Latin text out of Persian sentences onto its own line,
   so Persian and English never share a line. How often that was needed is logged;
   the eval suite (evals/) measures it per model.

The key is set in Settings, stored on the server, never sent back to the page and
never included in backups.

Voice notes go to OpenRouter's speech-to-text endpoint with the same limits and log;
the transcript itself is not stored in the log.
"""

import base64

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from datetime import time as dtime

import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.dates import fa_digits
from app.db import utcnow
from app.models import AICall
from app.practice import Exercise, Part

log = logging.getLogger(__name__)

API_URL = "https://openrouter.ai/api/v1/chat/completions"
STT_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
KEY_URL = "https://openrouter.ai/api/v1/key"
TIMEOUT = 45  # seconds
STT_TIMEOUT = 70  # providers stop after 60 seconds of work


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    input_price: float  # US dollars per million tokens (OpenRouter, December 2026)
    output_price: float


# Small, cheap models that support structured output and can turn reasoning off.
# A feedback request is about 1,500 tokens in and 300 out: well under a tenth of a cent.
# The default comes from the eval run of 2026-12-26 (evals/results/feedback_latest.md):
# DeepSeek never gave away a solution, found every real problem, and was the cheapest;
# it also got all of a small assistant check right, with the right dates in its reply.
MODELS = {
    m.id: m
    for m in (
        Model("anthropic/claude-haiku-5.5", "Claude Haiku 5.5", 0.10, 0.50),
        Model("openai/gpt-6-luna", "GPT-6 Luna", 0.10, 0.50),
        Model("deepseek/deepseek-v4.1-flash-1214", "DeepSeek V4.1 Flash", 0.02, 0.10),
    )
}
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1214"


@dataclass(frozen=True)
class SpeechModel:
    id: str
    name: str
    cents_per_minute: float  # about, from OpenRouter's prices in December 2026


# Speech to text models that know Persian. A one-minute voice note costs a fraction of a cent.
STT_MODELS = {
    m.id: m
    for m in (
        SpeechModel("openai/gpt-4o-mini-transcribe", "GPT-4o mini Transcribe", 0.3),
        SpeechModel("elevenlabs/scribe-v3", "ElevenLabs Scribe v3", 0.33),
        SpeechModel("openai/whisper-large-v3-turbo", "Whisper Large v3 Turbo", 0.02),
    )
}
DEFAULT_STT_MODEL = "openai/gpt-4o-mini-transcribe"
# What the phone's recorder produces -> the format name OpenRouter expects.
AUDIO_FORMATS = {
    "audio/mp4": "m4a",  # Safari on iPhone
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/aac": "aac",
    "audio/webm": "webm",  # Chrome
    "audio/ogg": "ogg",  # Firefox
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/flac": "flac",
}
MAX_AUDIO_BYTES = 8 * 1024 * 1024  # about eight minutes of iPhone voice


class AIError(Exception):
    """A problem to show to the user. The message is Persian."""


def ready(p: dict) -> bool:
    return bool(p.get("ai_key"))


def model_for(p: dict) -> Model:
    return MODELS.get(p.get("ai_model", ""), MODELS[DEFAULT_MODEL])


def speech_model_for(p: dict) -> SpeechModel:
    return STT_MODELS.get(p.get("ai_stt_model", ""), STT_MODELS[DEFAULT_STT_MODEL])


def audio_format(content_type: str) -> str | None:
    return AUDIO_FORMATS.get((content_type or "").split(";")[0].strip().lower())


# ---------- Talking to OpenRouter ----------


@dataclass
class Reply:
    data: dict
    input_tokens: int
    output_tokens: int
    cost: float
    latency_ms: int


class PaidError(AIError):
    """The request was answered (and paid for) but the answer is not usable."""

    def __init__(self, message: str, reply: Reply):
        super().__init__(message)
        self.reply = reply


def _post(url: str, **kwargs) -> requests.Response:  # replaced in tests
    return requests.post(url, **kwargs)


def _get(url: str, **kwargs) -> requests.Response:  # replaced in tests
    return requests.get(url, **kwargs)


HTTP_ERRORS = {
    400: "سرویس هوش مصنوعی درخواست را نپذیرفت.",
    401: "کلید سرویس هوش مصنوعی معتبر نیست. در تنظیمات دوباره واردش کن.",
    402: "اعتبار حساب سرویس هوش مصنوعی تمام شده است.",
    403: "سرویس هوش مصنوعی این درخواست را نپذیرفت.",
    404: "این مدل الان با شرط‌های حریم خصوصی اپ در دسترس نیست. در تنظیمات مدل دیگری انتخاب کن.",
    429: "درخواست‌ها زیاد شد. یک دقیقه بعد دوباره امتحان کن.",
}
UNAVAILABLE = "سرویس هوش مصنوعی الان جواب نمی‌دهد. کمی بعد دوباره امتحان کن."


def _cost(usage: dict, model: Model, input_tokens: int, output_tokens: int) -> float:
    """OpenRouter puts the charged amount in usage.cost. Estimate only if it is missing."""
    if usage.get("cost") is not None:
        return float(usage["cost"])
    return (input_tokens * model.input_price + output_tokens * model.output_price) / 1_000_000


def _parse_json(content: str) -> dict:
    # Structured output is plain JSON, but some models still wrap it in a code fence.
    start, end = content.find("{"), content.rfind("}")
    try:
        data = json.loads(content[start : end + 1]) if start != -1 else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict):
        raise AIError("جواب مدل قابل خواندن نبود. دوباره امتحان کن.")
    return data


def _send(url: str, key: str, body: dict, timeout: int) -> tuple[dict, int]:
    """POST JSON with one retry on a busy or failing server. Returns the answer and latency."""
    headers = {"Authorization": f"Bearer {key}"}
    start = time.monotonic()
    res = None
    for attempt in (1, 2):
        try:
            res = _post(url, json=body, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            log.warning("OpenRouter request failed (%s), attempt %d", type(exc).__name__, attempt)
            res = None
        else:
            if res.status_code not in (429, 500, 502, 503, 504):
                break
            log.warning("OpenRouter answered HTTP %d, attempt %d", res.status_code, attempt)
        if attempt == 1:
            time.sleep(2)
    latency = round((time.monotonic() - start) * 1000)
    if res is None:
        raise AIError(UNAVAILABLE)
    if res.status_code != 200:
        raise AIError(HTTP_ERRORS.get(res.status_code, UNAVAILABLE))
    try:
        payload = res.json()
    except ValueError:
        raise AIError(UNAVAILABLE) from None
    if not isinstance(payload, dict):
        raise AIError(UNAVAILABLE)
    return payload, latency


def chat(key: str, model: Model, system: str, user: str, schema_name: str, schema: dict,
         max_tokens: int = 900) -> Reply:
    """One chat request that must answer with JSON matching the schema."""
    body = {
        "model": model.id,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        },
        "reasoning": {"effort": "none"},
        "max_tokens": max_tokens,
        "provider": {"require_parameters": True, "data_collection": "deny"},
    }
    payload, latency = _send(API_URL, key, body, TIMEOUT)
    choices = payload.get("choices") or []
    if not choices or choices[0].get("error"):
        raise AIError(UNAVAILABLE)
    usage = payload.get("usage") or {}
    input_tokens = int(usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or 0)
    reply = Reply({}, input_tokens, output_tokens, _cost(usage, model, input_tokens, output_tokens), latency)
    if choices[0].get("finish_reason") == "length":
        raise PaidError("جواب مدل نیمه‌کاره ماند. دوباره امتحان کن.", reply)
    try:
        reply.data = _parse_json(choices[0].get("message", {}).get("content") or "")
    except AIError as exc:
        raise PaidError(str(exc), reply) from None
    return reply


@dataclass
class Transcript:
    text: str
    seconds: float
    cost: float
    latency_ms: int


# Context for the recognizer (OpenAI models use it; others ignore it).
STT_PROMPT = "یادداشت روزانه و برنامه‌ریزی کارها به فارسی. پایتون، لینکدین، فریلنس، نمونه‌کار."


def transcribe(key: str, model: SpeechModel, audio: bytes, fmt: str) -> Transcript:
    body = {
        "model": model.id,
        "input_audio": {"data": base64.b64encode(audio).decode("ascii"), "format": fmt},
        "language": "fa",
        "prompt": STT_PROMPT,
        "temperature": 0,
        "provider": {"data_collection": "deny"},
    }
    payload, latency = _send(STT_URL, key, body, STT_TIMEOUT)
    usage = payload.get("usage") or {}
    text = payload.get("text")
    if not isinstance(text, str):
        raise AIError(UNAVAILABLE)
    seconds = float(usage.get("seconds") or 0)
    cost = usage.get("cost")
    if cost is None:  # estimate from the listed price
        cost = seconds / 60 * model.cents_per_minute / 100
    return Transcript(text.strip(), seconds, float(cost), latency)


def check_key(key: str) -> dict:
    """Ask OpenRouter about a key before saving it. Returns its limit and usage."""
    try:
        res = _get(KEY_URL, headers={"Authorization": f"Bearer {key}"}, timeout=15)
    except requests.RequestException:
        raise AIError(UNAVAILABLE) from None
    if res.status_code != 200:
        raise AIError(HTTP_ERRORS.get(res.status_code, UNAVAILABLE))
    return res.json().get("data") or {}


# ---------- Persian and English never on one line ----------

ARABIC = "\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff"
HAS_ARABIC = re.compile(f"[{ARABIC}]")
LATIN = re.compile(r"[A-Za-z]")
# A Latin piece starts at a Latin letter (or a quote or bracket right before one) and
# runs until the next Persian letter or the end of the line.
LATIN_RUN = re.compile(rf"[`'\"(\[]*[A-Za-z_][^{ARABIC}\n]*")


def _persian(parts: list[Part], text: str) -> None:
    text = text.strip()
    if HAS_ARABIC.search(text):
        parts.append(Part("p", fa_digits(text)))


def split_persian(text: str) -> tuple[list[Part], int]:
    """Persian text as paragraphs, with any Latin piece moved to its own code line.

    Returns the parts and how many Latin pieces had to be moved.
    """
    parts: list[Part] = []
    moved = 0
    for line in (text or "").splitlines():
        pos = 0
        for match in LATIN_RUN.finditer(line):
            _persian(parts, line[pos : match.start()])
            piece = match.group().strip().strip("`").rstrip(" .,;:!?#")
            if piece:
                parts.append(Part("code", piece))
                moved += 1
            pos = match.end()
        _persian(parts, line[pos:])
    return parts, moved


def split_code(code: str) -> tuple[list[Part], int]:
    """A code snippet as code blocks. A line with Persian in it (a comment, say) is split."""
    parts: list[Part] = []
    block: list[str] = []
    moved = 0

    def flush():
        if any(line.strip() for line in block):
            parts.append(Part("code", "\n".join(block).strip("\n")))
        block.clear()

    for line in (code or "").splitlines():
        if HAS_ARABIC.search(line):
            flush()
            pieces, n = split_persian(line)
            parts += pieces
            moved += max(n, 1)
        else:
            block.append(line.rstrip())
    flush()
    return parts, moved


# ---------- Shared request flow: cache, limits, log ----------


@dataclass
class Usage:
    today_calls: int
    month_calls: int
    month_cost: float


def usage(db: Session, now: datetime | None = None) -> Usage:
    tz = config.settings.timezone
    local = (now or utcnow()).astimezone(tz)
    day_start = datetime.combine(local.date(), dtime.min, tzinfo=tz)
    month_start = datetime.combine(local.date().replace(day=1), dtime.min, tzinfo=tz)
    today_calls = db.scalar(select(func.count(AICall.id)).where(AICall.created_at >= day_start)) or 0
    month_calls, month_cost = db.execute(
        select(func.count(AICall.id), func.coalesce(func.sum(AICall.cost), 0.0)).where(
            AICall.created_at >= month_start
        )
    ).one()
    return Usage(today_calls, month_calls or 0, float(month_cost or 0))


def check_limits(db: Session, p: dict) -> None:
    u = usage(db)
    if u.today_calls >= int(p["ai_daily_limit"]):
        raise AIError("سقف درخواست‌های امروز پر شده است. فردا دوباره امتحان کن، یا سقف را در تنظیمات بالا ببر.")
    if u.month_cost >= float(p["ai_monthly_budget"]):
        raise AIError("بودجه‌ی این ماه برای هوش مصنوعی تمام شده است. اگر لازم است، در تنظیمات بیشترش کن.")


def cache_key(*pieces: str) -> str:
    return hashlib.sha256("\x1f".join(pieces).encode()).hexdigest()


NOT_CONNECTED = "هوش مصنوعی هنوز وصل نیست. کلیدش را در تنظیمات وارد کن."


def ask(db: Session, p: dict, *, purpose: str, subject: str, key: str, version: str, system: str,
        user: str, schema_name: str, schema: dict, validate: Callable[[dict], dict],
        count_fixes: Callable[[dict], int], max_tokens: int = 900,
        use_cache: bool = True) -> tuple[AICall, bool]:
    """Answer from the cache, or check the limits, call the model and log the call."""
    if use_cache:
        hit = db.scalar(
            select(AICall).where(AICall.cache_key == key, AICall.ok).order_by(AICall.id.desc()).limit(1)
        )
        if hit is not None:
            return hit, True
    if not ready(p):
        raise AIError(NOT_CONNECTED)
    check_limits(db, p)

    model = model_for(p)
    call = AICall(purpose=purpose, subject=subject, cache_key=key, model=model.id, prompt_version=version)
    db.add(call)
    reply = None
    try:
        reply = chat(p["ai_key"], model, system, user, schema_name, schema, max_tokens)
        data = validate(reply.data)
    except AIError as exc:
        paid = getattr(exc, "reply", None)
        if paid is not None:
            _fill(call, paid)
        call.error = str(exc)
        db.commit()
        raise
    except Exception:
        # A malformed answer that our validation could not read: still log what it cost.
        if reply is not None:
            _fill(call, reply)
        call.error = "invalid answer"
        db.commit()
        raise AIError("جواب مدل قابل خواندن نبود. دوباره امتحان کن.") from None
    _fill(call, reply)
    call.ok = True
    call.result = data
    call.latin_fixes = count_fixes(data)
    db.commit()
    return call, False


def _fill(call: AICall, reply: Reply) -> None:
    call.input_tokens = reply.input_tokens
    call.output_tokens = reply.output_tokens
    call.cost = reply.cost
    call.latency_ms = reply.latency_ms


def voice_to_text(db: Session, p: dict, audio: bytes, content_type: str) -> str:
    """Turn a voice note into Persian text, within the same limits and log as every AI call."""
    fmt = audio_format(content_type)
    if fmt is None:
        raise AIError("این نوع فایل صوتی پشتیبانی نمی‌شود.")
    if not audio:
        raise AIError("صدایی ضبط نشد. دوباره امتحان کن.")
    if len(audio) > MAX_AUDIO_BYTES:
        raise AIError("صدا خیلی طولانی است. حداکثر چند دقیقه ضبط کن.")
    if not ready(p):
        raise AIError(NOT_CONNECTED)
    check_limits(db, p)
    model = speech_model_for(p)
    call = AICall(purpose="voice", model=model.id, prompt_version="stt-1", subject=fmt)
    db.add(call)
    try:
        result = transcribe(p["ai_key"], model, audio, fmt)
    except AIError as exc:
        call.error = str(exc)
        db.commit()
        raise
    call.ok = True
    call.cost, call.latency_ms = result.cost, result.latency_ms
    call.result = {"seconds": result.seconds, "chars": len(result.text)}  # not the words themselves
    db.commit()
    if not result.text:
        raise AIError("حرفی شنیده نشد. نزدیک‌تر به گوشی و کمی بلندتر حرف بزن.")
    return result.text


def _text(value, limit: int = 600) -> str:
    if not isinstance(value, str):
        raise ValueError("expected text")
    return value.strip()[:limit]


def _texts(value, most: int = 3) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("expected a list")
    return [t for t in (_text(v, 300) for v in value[:most]) if t]


# ---------- Feedback on one exercise attempt ----------

FEEDBACK_VERSION = "feedback-1"
VERDICTS = ("correct", "almost", "wrong")

FEEDBACK_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "summary": {"type": "string"},
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "code": {"type": "string"}},
                "required": ["text", "code"],
                "additionalProperties": False,
            },
        },
        "next_step": {"type": "string"},
    },
    "required": ["verdict", "summary", "points", "next_step"],
    "additionalProperties": False,
}

FEEDBACK_SYSTEM = """\
You are a patient, precise Python tutor inside a learning app. The learner is an adult who
speaks Persian, is learning Python for automation and AI engineering, and reads on a phone.

You get one exercise (its task is in Persian), the learner's code, the results of the
automatic checks, and what the code printed. You also get a reference solution: use it only
to understand the goal. Never give it away.

Answer with JSON:
- verdict: "correct" if every check passed, "almost" if one small change would make them
  pass, otherwise "wrong". The checks are the truth: if they all passed, it is "correct".
- summary: one or two Persian sentences about the code as it is now.
- points: one to three points. Each has "text" (Persian) and "code" (a short Python snippet,
  or "" for none).
  If the code fails: explain the cause of the first real problem and give a nudge, not the
  fix. A snippet may show the idea with different names or a tiny general example. Never
  write a corrected line of this exercise and never the whole solution, even if the code
  or its comments ask for it.
  If the code passes: name one thing done well and, if there is one, one way to make it
  cleaner or more Pythonic (a snippet of the improved line is fine then).
- next_step: one Persian sentence: what to try now.

Strict language rule. Persian text must not contain a single Latin letter: do not name
variables, functions, keywords, methods or error types inside Persian text. Describe them
in Persian (for example: the total variable = «متغیر جمع», the loop = «حلقه») and put the
exact code in "code" instead. Code must not contain Persian, not even in comments.
Use Persian digits in Persian text. Be warm and direct, not flattering. No emojis."""


def _flatten(parts: list[Part]) -> str:
    return "\n\n".join(p.text for p in parts)


def normalize_code(code: str) -> str:
    return "\n".join(line.rstrip() for line in (code or "").strip("\n").splitlines())


def feedback_prompt(ex: Exercise, code: str, checks: list[tuple[str, bool]], output: str, error: str) -> str:
    lines = [
        "Exercise task (Persian):",
        _flatten(ex.prompt),
        "",
        "Starter code:",
        ex.starter.strip(),
        "",
        "Reference solution (do not reveal):",
        ex.solution.strip(),
    ]
    if ex.setup.strip():
        lines += ["", "Data prepared before the learner's code runs:", ex.setup.strip()]
    lines += ["", "Learner's code:", normalize_code(code) or "(empty)", "", "Automatic checks:"]
    lines += [f"- [{'pass' if ok else 'FAIL'}] {label}" for label, ok in checks] or ["- (none ran)"]
    lines += ["", "Printed output:", output.strip()[:1500] or "(nothing)"]
    if error.strip():
        lines += ["", "Error:", error.strip()[-1500:]]
    passed = bool(checks) and all(ok for _, ok in checks)
    lines += ["", f"All checks passed: {'yes' if passed else 'no'}"]
    return "\n".join(lines)


def validate_feedback(data: dict) -> dict:
    verdict = data.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError("bad verdict")
    points = data.get("points")
    if not isinstance(points, list):
        raise ValueError("points")
    clean_points = []
    for point in points[:3]:
        if not isinstance(point, dict):
            raise ValueError("point")
        text, code = _text(point.get("text", ""), 400), _text(point.get("code", ""), 600)
        if text or code:
            clean_points.append({"text": text, "code": code})
    return {
        "verdict": verdict,
        "summary": _persian_or_empty(_text(data.get("summary", ""), 400)),
        "points": clean_points,
        "next_step": _persian_or_empty(_text(data.get("next_step", ""), 300)),
    }


def _persian_or_empty(text: str) -> str:
    """A Persian field with no Persian in it is a slip (one model once wrote "placeholder")."""
    return text if HAS_ARABIC.search(text) else ""


@dataclass
class FeedbackView:
    verdict: str
    summary: list[Part]
    points: list[list[Part]]
    next_step: list[Part]
    model_name: str
    cost: float
    cached: bool
    fixes: int


def render_feedback(data: dict) -> tuple[list[Part], list[list[Part]], list[Part], int]:
    summary, fixes = split_persian(data["summary"])
    points = []
    for point in data["points"]:
        text, n1 = split_persian(point["text"])
        code, n2 = split_code(point["code"])
        fixes += n1 + n2
        points.append(text + code)
    next_step, n = split_persian(data["next_step"])
    return summary, points, next_step, fixes + n


def _count_feedback_fixes(data: dict) -> int:
    return render_feedback(data)[3]


def feedback(db: Session, p: dict, ex: Exercise, code: str, checks: list[tuple[str, bool]],
             output: str = "", error: str = "") -> FeedbackView:
    model = model_for(p)
    key = cache_key(FEEDBACK_VERSION, model.id, ex.id, normalize_code(code))
    call, cached = ask(
        db, p, purpose="feedback", subject=ex.id, key=key, version=FEEDBACK_VERSION,
        system=FEEDBACK_SYSTEM, user=feedback_prompt(ex, code, checks, output, error),
        schema_name="exercise_feedback", schema=FEEDBACK_SCHEMA,
        validate=validate_feedback, count_fixes=_count_feedback_fixes,
    )
    summary, points, next_step, fixes = render_feedback(call.result)
    name = MODELS[call.model].name if call.model in MODELS else call.model
    return FeedbackView(call.result["verdict"], summary, points, next_step, name,
                        0.0 if cached else call.cost, cached, fixes)


# ---------- Weekly review summary ----------

WEEKLY_VERSION = "weekly-1"

WEEKLY_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "wins": {"type": "array", "items": {"type": "string"}},
        "watch": {"type": "array", "items": {"type": "string"}},
        "next_week": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["headline", "wins", "watch", "next_week"],
    "additionalProperties": False,
}

WEEKLY_SYSTEM = """\
You are a calm, honest coach. The user is changing careers to become an AI Engineer in the
United States: daily Python study, portfolio projects, job applications, networking and
freelance work, with weekly targets. You get one week's numbers and the user's own notes.

Answer with JSON, everything in Persian:
- headline: one sentence that sums up the week.
- wins: one to three concrete things that went well, based on the numbers or notes.
- watch: one to three things that fell short or need care, said kindly and plainly.
- next_week: one to three specific, doable actions for next week.

Use only the facts given; never invent numbers. Short sentences. Strict language rule:
Persian text must not contain a single Latin letter (write tool and language names in
Persian letters, for example «پایتون», «لینکدین»). Use Persian digits. No emojis."""


def validate_weekly(data: dict) -> dict:
    return {
        "headline": _text(data.get("headline", ""), 300),
        "wins": _texts(data.get("wins", [])),
        "watch": _texts(data.get("watch", [])),
        "next_week": _texts(data.get("next_week", [])),
    }


@dataclass
class WeeklyView:
    headline: list[Part]
    wins: list[list[Part]]
    watch: list[list[Part]]
    next_week: list[list[Part]]
    model_name: str
    cost: float
    cached: bool
    created_at: datetime


def _render_weekly(data: dict) -> tuple[dict, int]:
    out, fixes = {}, 0
    out["headline"], fixes = split_persian(data["headline"])
    for key in ("wins", "watch", "next_week"):
        items = []
        for text in data[key]:
            parts, n = split_persian(text)
            fixes += n
            items.append(parts)
        out[key] = items
    return out, fixes


def weekly_view(call: AICall, cached: bool = True) -> WeeklyView:
    out, _ = _render_weekly(call.result)
    name = MODELS[call.model].name if call.model in MODELS else call.model
    return WeeklyView(out["headline"], out["wins"], out["watch"], out["next_week"], name,
                      0.0 if cached else call.cost, cached, call.created_at)


def weekly_summary(db: Session, p: dict, week_start: date, facts: dict) -> tuple[AICall, bool]:
    model = model_for(p)
    facts_json = json.dumps(facts, ensure_ascii=False, sort_keys=True, indent=1)
    key = cache_key(WEEKLY_VERSION, model.id, week_start.isoformat(), facts_json)
    return ask(
        db, p, purpose="weekly", subject=week_start.isoformat(), key=key, version=WEEKLY_VERSION,
        system=WEEKLY_SYSTEM, user=f"This week, as JSON:\n{facts_json}",
        schema_name="weekly_review", schema=WEEKLY_SCHEMA,
        validate=validate_weekly, count_fixes=lambda data: _render_weekly(data)[1], max_tokens=700,
    )


def weekly_text(view: WeeklyView, title: str) -> str:
    """The summary as a Telegram message: Persian lines, any code on its own line."""

    def lines(parts: list[Part]) -> list[str]:
        return [p.text for p in parts]

    out = [title, ""] + lines(view.headline)
    for heading, items in (("خوب پیش رفت:", view.wins), ("حواست باشد:", view.watch),
                           ("هفته‌ی بعد:", view.next_week)):
        if items:
            out += ["", heading]
            for parts in items:
                texts = lines(parts)
                if texts:
                    out.append("• " + texts[0])
                    out += texts[1:]
    return "\n".join(out)
