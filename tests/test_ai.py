"""AI feedback and the weekly review. OpenRouter is replaced by a fake: no test spends money."""

import json

import pytest
from sqlalchemy import select

from app import ai, backup, prefs, telegram
from app.models import AICall, WeekReview
from app.practice import catalog
from tests.conftest import HX

KEY = "sk-or-test-key-never-shown"


class FakeResponse:
    def __init__(self, status: int = 200, payload: dict | None = None):
        self.status_code = status
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


def completion(data: dict | str, cost: float = 0.0004, finish: str = "stop") -> FakeResponse:
    content = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return FakeResponse(200, {
        "id": "gen-1",
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 1400, "completion_tokens": 260, "total_tokens": 1660, "cost": cost},
    })


GOOD_FEEDBACK = {
    "verdict": "almost",
    "summary": "ساختار درست است، فقط پیام هنوز از متغیرها ساخته نمی‌شود.",
    "points": [
        {"text": "متن داخل گیومه را با نام متغیرها پر کن، نه با کلمه‌های ثابت.", "code": 'city = "Tehran"\nprint(f"I live in {city}")'},
    ],
    "next_step": "یک حرف قبل از گیومه کم است. پیدایش کن و دوباره بررسی کن.",
}


@pytest.fixture
def calls(monkeypatch):
    """Record every request that would go to OpenRouter, and answer from a queue."""
    sent: list[dict] = []
    replies: list[FakeResponse] = []

    def fake_post(url, **kwargs):
        sent.append({"url": url, **kwargs})
        return replies.pop(0) if replies else completion(GOOD_FEEDBACK)

    monkeypatch.setattr(ai, "_post", fake_post)
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    return sent, replies


@pytest.fixture
def connected(db):
    prefs.set_many(db, {"ai_key": KEY})
    return db


def feedback_body(code: str = 'message = "{first_name}"\nprint(message)'):
    return {
        "code": code,
        "checks": [{"label": "x", "passed": False}, {"label": "y", "passed": True}],
        "output": "{first_name}\n",
        "error": "",
    }


# ---------- Persian and English never on one line ----------


def test_latin_inside_persian_moves_to_its_own_line():
    parts, moved = ai.split_persian("اول متغیر total را صفر کن، بعد از print(x) استفاده کن.")
    assert [p.kind for p in parts] == ["p", "code", "p", "code", "p"]
    assert parts[1].text == "total" and parts[3].text == "print(x)"
    assert moved == 2
    assert all(not ai.LATIN.search(p.text) for p in parts if p.kind == "p")


def test_clean_persian_is_untouched_and_gets_persian_digits():
    parts, moved = ai.split_persian("سه خط را درست کن، 3 بار امتحان کن.")
    assert moved == 0 and len(parts) == 1 and "۳" in parts[0].text


def test_persian_comment_in_code_is_split_out():
    parts, moved = ai.split_code("x = 0  # مقدار اولیه\ny = 1\nz = 2")
    assert [p.kind for p in parts] == ["code", "p", "code"]
    assert parts[2].text == "y = 1\nz = 2"
    assert moved == 1


# ---------- Feedback on an exercise ----------


def test_feedback_needs_a_key(auth, calls):
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    assert res.status_code == 200
    assert "در تنظیمات" in res.text
    assert calls[0] == []


def test_feedback_request_is_private_strict_and_cheap(auth, connected, calls):
    sent, _ = calls
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    assert res.status_code == 200
    assert "نزدیک" in res.text and "قدم بعدی" in res.text
    assert len(sent) == 1
    body = sent[0]["json"]
    assert sent[0]["url"] == ai.API_URL
    assert sent[0]["headers"]["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == ai.DEFAULT_MODEL
    assert body["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert body["reasoning"] == {"effort": "none"}
    assert body["response_format"]["json_schema"]["strict"] is True
    prompt = body["messages"][1]["content"]
    # The check labels come from the exercise file, not from the page.
    labels = [c.label for c in catalog().exercises["variables-code"].checks]
    assert f"[FAIL] {labels[0]}" in prompt and f"[pass] {labels[1]}" in prompt
    assert KEY not in res.text

    call = connected.scalars(select(AICall)).one()
    assert call.ok and call.purpose == "feedback" and call.subject == "variables-code"
    assert call.cost == pytest.approx(0.0004) and call.input_tokens == 1400
    assert call.latin_fixes == 0


def test_same_code_is_answered_from_the_log(auth, connected, calls):
    sent, _ = calls
    auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("message = \"{first_name}\"   \nprint(message)\n"))
    assert "بدون هزینه" in res.text
    assert len(sent) == 1
    assert len(connected.scalars(select(AICall)).all()) == 1


def test_latin_in_the_answer_never_shares_a_line(auth, connected, calls):
    _, replies = calls
    leaky = dict(GOOD_FEEDBACK, summary="متغیر message هنوز خالی است.")
    replies.append(completion(leaky))
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    assert '<pre class="code-block" dir="ltr"><code>message</code></pre>' in res.text
    assert connected.scalars(select(AICall)).one().latin_fixes == 1


def test_daily_limit_stops_spending(auth, connected, calls):
    sent, _ = calls
    prefs.set_many(connected, {"ai_daily_limit": 1})
    auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("a = 1"))
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("a = 2"))
    assert "سقف درخواست‌های امروز" in res.text
    assert len(sent) == 1


def test_monthly_budget_stops_spending(auth, connected, calls):
    sent, _ = calls
    prefs.set_many(connected, {"ai_monthly_budget": 0.1})
    connected.add(AICall(purpose="feedback", model=ai.DEFAULT_MODEL, prompt_version="x", ok=True, cost=0.25))
    connected.commit()
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    assert "بودجه‌ی این ماه" in res.text
    assert sent == []


def test_bad_key_and_broken_answers_are_logged(auth, connected, calls):
    _, replies = calls
    replies.append(FakeResponse(401, {"error": {"message": "No auth credentials found"}}))
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("a = 1"))
    assert "معتبر نیست" in res.text

    replies.append(completion("this is not json", cost=0.0002))
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("a = 2"))
    assert "قابل خواندن نبود" in res.text

    replies.append(completion({"verdict": "great", "summary": "", "points": [], "next_step": ""}, cost=0.0003))
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body("a = 3"))
    assert "قابل خواندن نبود" in res.text

    rows = connected.scalars(select(AICall).order_by(AICall.id)).all()
    assert [r.ok for r in rows] == [False, False, False]
    assert [r.cost for r in rows] == [0.0, 0.0002, 0.0003]  # what was paid is still counted


def test_server_errors_are_retried_once(auth, connected, calls):
    sent, replies = calls
    replies += [FakeResponse(502), completion(GOOD_FEEDBACK)]
    res = auth.post("/app/practice/x/variables-code/feedback", json=feedback_body())
    assert "نزدیک" in res.text and len(sent) == 2


def test_feedback_only_for_code_exercises(auth, connected, calls):
    assert auth.post("/app/practice/x/variables-predict/feedback", json=feedback_body()).status_code == 404
    assert auth.post("/app/practice/x/nope/feedback", json=feedback_body()).status_code == 404


def test_feedback_needs_login(client, calls):
    assert client.post("/app/practice/x/variables-code/feedback", json=feedback_body()).status_code == 401


def test_feedback_button_shows_only_when_connected(auth, db):
    assert 'id="ai-btn"' not in auth.get("/app/practice/x/variables-code").text
    prefs.set_many(db, {"ai_key": KEY})
    assert 'id="ai-btn"' in auth.get("/app/practice/x/variables-code").text
    assert 'id="ai-btn"' not in auth.get("/app/practice/x/variables-predict").text


def test_prompt_never_trusts_page_labels():
    ex = catalog().exercises["loops-code"]
    prompt = ai.feedback_prompt(ex, "total = 0", [(ex.checks[0].label, True)], "", "")
    assert "Reference solution (do not reveal)" in prompt
    assert "All checks passed: yes" in prompt


# ---------- Settings ----------


def test_connect_checks_the_key_and_never_shows_it(auth, db, monkeypatch):
    seen = []

    def fake_get(url, **kwargs):
        seen.append(kwargs["headers"]["Authorization"])
        return FakeResponse(200, {"data": {"label": "sk-or-...", "limit": None}})

    monkeypatch.setattr(ai, "_get", fake_get)
    res = auth.post("/app/settings/ai", data={"key": KEY}, headers=HX)
    assert "وصل شد" in res.text and KEY not in res.text
    assert seen == [f"Bearer {KEY}"]
    assert prefs.get(db, "ai_key") == KEY
    assert KEY not in auth.get("/app/settings").text

    res = auth.post("/app/settings/ai/options", data={"model": "openai/gpt-6-luna", "daily_limit": "5",
                                                     "budget": "2.5"}, headers=HX)
    assert "ذخیره شد" in res.text
    db.expire_all()
    p = prefs.get_all(db)
    assert (p["ai_model"], p["ai_daily_limit"], p["ai_monthly_budget"]) == ("openai/gpt-6-luna", 5, 2.5)

    auth.post("/app/settings/ai/options", data={"model": "evil/model", "daily_limit": "9999", "budget": "nan"}, headers=HX)
    db.expire_all()
    p = prefs.get_all(db)
    assert (p["ai_model"], p["ai_daily_limit"], p["ai_monthly_budget"]) == ("openai/gpt-6-luna", 200, 2.5)

    auth.post("/app/settings/ai/disconnect", headers=HX)
    db.expire_all()
    assert prefs.get(db, "ai_key") == ""


def test_wrong_key_is_not_saved(auth, db, monkeypatch):
    monkeypatch.setattr(ai, "_get", lambda url, **kw: FakeResponse(401))
    res = auth.post("/app/settings/ai", data={"key": "sk-or-wrong"}, headers=HX)
    assert "معتبر نیست" in res.text
    assert prefs.get(db, "ai_key") == ""


def test_backups_never_hold_the_key(connected):
    data = backup.export_data(connected)
    assert KEY not in json.dumps(data)
    assert "ai_calls" in data["tables"] and "week_reviews" in data["tables"]


# ---------- Weekly review ----------

WEEKLY = {
    "headline": "هفته‌ی منظمی بود، ولی درخواست کار عقب ماند.",
    "wins": ["هر روز تمرین پایتون انجام شد."],
    "watch": ["فقط دو درخواست کار فرستاده شد."],
    "next_week": ["هر روز دو درخواست کار بفرست.", "پروژه‌ی نمونه‌کار را در لینکدین معرفی کن."],
}


def test_review_page_and_notes(auth, db):
    res = auth.get("/app/review")
    assert res.status_code == 200 and "مرور هفتگی" in res.text
    assert "هوش مصنوعی را در تنظیمات وصل کن" in res.text
    assert auth.get("/app/review?o=-2").status_code == 200
    assert auth.get("/app/review?o=5").status_code == 200  # clamped to this week

    res = auth.post("/app/review/notes", data={"went_well": "هر روز تمرین کردم", "hard": "", "next_focus": "درخواست کار"},
                    headers=HX)
    assert "ذخیره شد" in res.text and "هر روز تمرین کردم" in res.text
    review = db.scalars(select(WeekReview)).one()
    assert review.next_focus == "درخواست کار"


def test_weekly_summary_with_numbers_and_notes(auth, connected, calls):
    sent, replies = calls
    auth.post("/app/review/notes", data={"went_well": "تمرکز خوب", "hard": "", "next_focus": ""}, headers=HX)
    replies.append(completion(WEEKLY, cost=0.0006))
    res = auth.post("/app/review/summary", headers=HX)
    assert res.status_code == 200
    assert "هفته‌ی منظمی بود" in res.text and "حواست باشد" in res.text
    facts = json.loads(sent[0]["json"]["messages"][1]["content"].split("\n", 1)[1])
    assert facts["my_notes"]["went_well"] == "تمرکز خوب"
    assert "hours" in facts and "weekly_targets" in facts

    # Same numbers and notes: no new request.
    auth.post("/app/review/summary", headers=HX)
    assert len(sent) == 1
    assert "هفته‌ی منظمی بود" in auth.get("/app/review").text


def test_weekly_summary_to_telegram(auth, connected, calls, monkeypatch):
    _, replies = calls
    replies.append(completion(WEEKLY))
    auth.post("/app/review/summary", headers=HX)
    res = auth.post("/app/review/telegram", headers=HX)
    assert "تلگرام" in res.text and "note bad" in res.text  # not connected yet

    prefs.set_many(connected, {"telegram_token": "123:abc", "telegram_chat": "42"})
    sent = []
    monkeypatch.setattr(telegram, "send_message", lambda token, chat, text: sent.append(text))
    res = auth.post("/app/review/telegram", headers=HX)
    assert "به تلگرام فرستاده شد" in res.text
    lines = sent[0].splitlines()
    assert lines[0].startswith("مرور هفتگی")
    assert "• هر روز دو درخواست کار بفرست." in lines
    # Persian and English never share a line.
    for line in lines:
        assert not (ai.HAS_ARABIC.search(line) and ai.LATIN.search(line)), line


def test_weekly_reminder_opens_the_review(db):
    from datetime import datetime

    from app import config, scheduler

    sunday_evening = datetime(2026, 12, 27, 18, 5, tzinfo=config.settings.timezone)
    prefs.set_many(db, {"remind_blocks": False, "backup_on": False})
    due = [r for r in scheduler.collect_due(db, sunday_evening) if r.key.startswith("weekly:")]
    assert due and due[0].path == "/app/review"


def test_persian_fields_without_persian_are_dropped():
    data = ai.validate_feedback({**GOOD_FEEDBACK, "next_step": "placeholder", "summary": "  "})
    assert data["next_step"] == "" and data["summary"] == ""
    assert ai.validate_feedback(GOOD_FEEDBACK)["next_step"] == GOOD_FEEDBACK["next_step"]


def test_default_model_is_listed_and_used_when_nothing_is_saved():
    assert ai.DEFAULT_MODEL in ai.MODELS
    assert prefs.DEFAULTS["ai_model"] == ai.DEFAULT_MODEL
    assert ai.model_for({}).id == ai.DEFAULT_MODEL
