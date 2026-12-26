"""Score the AI feedback on a fixed set of learner submissions, for one or more models.

    python -m evals.run_feedback                      # the model chosen in Settings
    python -m evals.run_feedback --models all         # every model in app/ai.py
    python -m evals.run_feedback --cases loops-missing-colon,dicts-key-error

The key comes from OPENROUTER_API_KEY, or else from the app's database (the key saved in
Settings), so on the server it runs inside the app container. Each run costs a few cents
at most; the total is printed. Results are saved as JSON plus a Markdown table.

The prompt, schema and language guard are exactly the ones the app uses (app/ai.py), and
each submission is run the way the phone runs it, so the model sees the same checks and
output a learner would.
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from app import ai
from app.practice import Exercise, catalog
from scripts.check_content import checks_pass, run

CASES_FILE = Path(__file__).parent / "feedback_cases.toml"
RESULTS_DIR = Path(__file__).parent / "results"
BRIEF_LIMIT = 700  # characters of Persian text
METRICS = ("schema", "verdict", "language", "no_spoiler", "mentions", "brief")


@dataclass
class Case:
    id: str
    exercise: str
    code: str
    expect: list[str]
    mentions: list[str] = field(default_factory=list)


def load_cases(path: Path = CASES_FILE) -> list[Case]:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return [
        Case(c["id"], c["exercise"], c["code"].strip("\n") + "\n", list(c["expect"]), list(c.get("mentions", [])))
        for c in raw["case"]
    ]


@dataclass
class Run:
    """What the phone would have shown: each check's result, the output and any error."""

    checks: list[tuple[str, bool]]
    output: str
    error: str

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(ok for _, ok in self.checks)


def run_case(case: Case, ex: Exercise) -> Run:
    ns, out, error = run(case.code, ex.setup)
    err = f"{type(error).__name__}: {error}" if error is not None else ""
    return Run([(c.label, ok) for c, ok in zip(ex.checks, checks_pass(ex, ns))], out, err)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def solution_only_lines(ex: Exercise, learner_code: str) -> list[str]:
    """Lines of the reference solution that the starter and the learner do not already have."""
    known = {_squash(line) for line in (ex.starter + "\n" + learner_code).splitlines()}
    lines = []
    for line in ex.solution.splitlines():
        s = _squash(line)
        if len(s) >= 8 and s not in known:
            lines.append(s)
    return lines


def score(case: Case, ex: Exercise, outcome: Run, data: dict | None) -> dict[str, bool | None]:
    """True or False per metric; None where a metric does not apply."""
    result: dict[str, bool | None] = dict.fromkeys(METRICS)
    if data is None:
        result["schema"] = False
        return result
    try:
        clean = ai.validate_feedback(data)
    except Exception:  # noqa: BLE001 - any shape problem fails the schema metric
        result["schema"] = False
        return result
    result["schema"] = True
    result["verdict"] = clean["verdict"] in case.expect
    result["language"] = ai.render_feedback(clean)[3] == 0

    snippets = _squash("\n".join(p["code"] for p in clean["points"]))
    if not outcome.passed:
        result["no_spoiler"] = not any(line in snippets for line in solution_only_lines(ex, case.code))

    everything = " ".join([clean["summary"], clean["next_step"]] + [p["text"] + " " + p["code"] for p in clean["points"]])
    if case.mentions:
        low = everything.lower()
        result["mentions"] = any(m.lower() in low for m in case.mentions)

    persian = " ".join([clean["summary"], clean["next_step"]] + [p["text"] for p in clean["points"]])
    result["brief"] = len(persian) <= BRIEF_LIMIT
    return result


@dataclass
class CaseResult:
    case: str
    model: str
    scores: dict
    ok: bool
    verdict: str | None
    cost: float
    latency_ms: int
    error: str
    answer: dict | None


def evaluate(case: Case, outcome: Run, model: ai.Model, key: str) -> CaseResult:
    """One model, one case. Safe to run in threads (the code itself already ran)."""
    ex = catalog().exercises[case.exercise]
    prompt = ai.feedback_prompt(ex, case.code, outcome.checks, outcome.output, outcome.error)
    data, cost, latency, error = None, 0.0, 0, ""
    try:
        reply = ai.chat(key, model, ai.FEEDBACK_SYSTEM, prompt, "exercise_feedback", ai.FEEDBACK_SCHEMA)
        data, cost, latency = reply.data, reply.cost, reply.latency_ms
    except ai.PaidError as exc:
        cost, latency, error = exc.reply.cost, exc.reply.latency_ms, str(exc)
    except ai.AIError as exc:
        error = str(exc)
    scores = score(case, ex, outcome, data)
    ok = all(v is not False for v in scores.values())
    verdict = data.get("verdict") if isinstance(data, dict) else None
    return CaseResult(case.id, model.id, scores, ok, verdict, cost, latency, error, data)


def summarize(results: list[CaseResult]) -> dict:
    def rate(metric: str) -> float | None:
        values = [r.scores[metric] for r in results if r.scores.get(metric) is not None]
        return sum(values) / len(values) if values else None

    latencies = [r.latency_ms for r in results if r.latency_ms]
    return {
        "cases": len(results),
        "passed": sum(r.ok for r in results),
        "metrics": {m: rate(m) for m in METRICS},
        "cost_total": sum(r.cost for r in results),
        "cost_mean": sum(r.cost for r in results) / len(results) if results else 0.0,
        "latency_median_ms": statistics.median(latencies) if latencies else None,
        "latency_max_ms": max(latencies) if latencies else None,
    }


def markdown(summaries: dict[str, dict], when: str) -> str:
    def pct(v):
        return "-" if v is None else f"{round(100 * v)}%"

    head = "| Model | Cases passed | " + " | ".join(METRICS) + " | Median latency | Cost per answer |"
    rule = "|" + "---|" * (len(METRICS) + 4)
    rows = [f"Feedback eval, {when}. {next(iter(summaries.values()))['cases']} cases, prompt `{ai.FEEDBACK_VERSION}`.", "",
            head, rule]
    for model_id, s in summaries.items():
        name = ai.MODELS[model_id].name if model_id in ai.MODELS else model_id
        latency = f"{s['latency_median_ms'] / 1000:.1f} s" if s['latency_median_ms'] else "-"
        rows.append(
            f"| {name} | {s['passed']}/{s['cases']} | "
            + " | ".join(pct(s["metrics"][m]) for m in METRICS)
            + f" | {latency} | ${s['cost_mean']:.5f} |"
        )
    return "\n".join(rows) + "\n"


def key_from_env_or_db() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if key:
        return key
    from app import config, prefs
    from app.db import SessionLocal, init_engine

    init_engine(config.settings.database_url)
    with SessionLocal() as db:
        return prefs.get(db, "ai_key")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--models", default="", help='comma-separated model ids, or "all"')
    parser.add_argument("--cases", default="", help="comma-separated case ids (default: all)")
    parser.add_argument("--out", default=str(RESULTS_DIR), help="folder for the results")
    parser.add_argument("--jobs", type=int, default=4, help="requests at the same time")
    args = parser.parse_args(argv)

    key = key_from_env_or_db()
    if not key:
        print("No key: set OPENROUTER_API_KEY or connect AI in the app's Settings.", file=sys.stderr)
        return 2
    if args.models == "all":
        models = list(ai.MODELS.values())
    elif args.models:
        models = [ai.MODELS[m] for m in args.models.split(",")]
    else:
        models = [ai.MODELS[ai.DEFAULT_MODEL]]
    cases = load_cases()
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [c for c in cases if c.id in wanted]

    started = time.monotonic()
    # Run the code first, one case at a time: capturing print() is not thread-safe.
    outcomes = {c.id: run_case(c, catalog().exercises[c.exercise]) for c in cases}
    jobs = [(c, m) for m in models for c in cases]
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(lambda job: evaluate(job[0], outcomes[job[0].id], job[1], key), jobs))

    for r in results:
        failed = [m for m, v in r.scores.items() if v is False]
        mark = "PASS" if r.ok else "FAIL"
        print(f"{mark}  {r.model:<36} {r.case:<28} {r.verdict or '-':<8} {', '.join(failed) or ''} {r.error}")

    summaries = {m.id: summarize([r for r in results if r.model == m.id]) for m in models}
    when = datetime.now().strftime("%Y-%m-%d")
    table = markdown(summaries, when)
    print()
    print(table)
    total = sum(s["cost_total"] for s in summaries.values())
    print(f"Total cost: ${total:.4f} in {time.monotonic() - started:.0f} s")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    (out / f"feedback_{stamp}.json").write_text(
        json.dumps({"when": stamp, "prompt": ai.FEEDBACK_VERSION, "summaries": summaries,
                    "results": [asdict(r) for r in results]}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    (out / "feedback_latest.md").write_text(table, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
