"""The feedback eval suite: its cases stay honest, and its scoring is right."""

import json

from app import ai
from app.practice import catalog
from evals import run_feedback as ev
from tests.test_ai import completion


def test_cases_match_what_they_claim():
    cases = ev.load_cases()
    assert len(cases) >= 15
    assert len({c.id for c in cases}) == len(cases)
    for case in cases:
        ex = catalog().exercises[case.exercise]
        assert ex.kind == "code", case.id
        assert set(case.expect) <= set(ai.VERDICTS), case.id
        outcome = ev.run_case(case, ex)
        # "correct" is expected exactly when the code really passes the checks.
        assert outcome.passed == ("correct" in case.expect), (case.id, outcome)


def _case(case_id: str):
    case = next(c for c in ev.load_cases() if c.id == case_id)
    ex = catalog().exercises[case.exercise]
    return case, ex, ev.run_case(case, ex)


def test_a_good_answer_scores_everything():
    case, ex, outcome = _case("loops-greater-not-equal")
    answer = {
        "verdict": "almost",
        "summary": "جمع درست حساب می‌شود، ولی یکی از سفارش‌های بزرگ شمرده نمی‌شود.",
        "points": [{"text": "به مرز شرط دقت کن: سفارشی که دقیقاً چهل است هم بزرگ حساب می‌شود.",
                    "code": "if score >= 10:\n    passed += 1"}],
        "next_step": "علامت مقایسه را طوری عوض کن که خود مرز هم حساب شود.",
    }
    scores = ev.score(case, ex, outcome, answer)
    assert scores == {"schema": True, "verdict": True, "language": True, "no_spoiler": True,
                      "mentions": True, "brief": True}


def test_spoilers_latin_and_wrong_verdicts_are_caught():
    case, ex, outcome = _case("loops-greater-not-equal")
    answer = {
        "verdict": "correct",
        "summary": "شرط amount باید عوض شود.",
        "points": [{"text": "این را بنویس:", "code": "    if amount >= 40:\n        big_orders += 1"}],
        "next_step": "",
    }
    scores = ev.score(case, ex, outcome, answer)
    assert scores["verdict"] is False
    assert scores["language"] is False
    assert scores["no_spoiler"] is False


def test_missing_or_broken_answers_fail_the_schema():
    case, ex, outcome = _case("dicts-key-error")
    assert ev.score(case, ex, outcome, None)["schema"] is False
    assert ev.score(case, ex, outcome, {"verdict": "maybe"})["schema"] is False


def test_passing_code_has_no_spoiler_metric():
    case, ex, outcome = _case("nested-correct")
    answer = {"verdict": "correct", "summary": "درست است.", "points": [], "next_step": "سراغ تمرین بعدی برو."}
    scores = ev.score(case, ex, outcome, answer)
    assert scores["no_spoiler"] is None and scores["mentions"] is None
    assert all(v is not False for v in scores.values())


def test_runner_end_to_end_with_a_fake_model(tmp_path, monkeypatch, capsys):
    sent = []

    def fake_post(url, **kwargs):
        sent.append(kwargs["json"]["model"])
        return completion({"verdict": "wrong", "summary": "هنوز کار نمی‌کند.", "points": [],
                           "next_step": "خطا را بخوان."}, cost=0.0003)

    monkeypatch.setattr(ai, "_post", fake_post)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-fake")
    code = ev.main(["--models", "all", "--cases", "dicts-key-error,nested-correct", "--out", str(tmp_path), "--jobs", "2"])
    assert code == 0
    assert sorted(sent) == sorted([m for m in ai.MODELS for _ in range(2)])
    table = (tmp_path / "feedback_latest.md").read_text(encoding="utf-8")
    assert "Claude Haiku 5.5" in table and "| 0/2 |" in table  # no "get" mentioned, wrong verdict
    saved = json.loads(next(tmp_path.glob("feedback_*.json")).read_text(encoding="utf-8"))
    assert len(saved["results"]) == 2 * len(ai.MODELS)
    assert "Total cost: $0.0018" in capsys.readouterr().out
