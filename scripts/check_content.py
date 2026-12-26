"""Check every exercise in app/content/python, the same way the phone checks my answers.

    python -m scripts.check_content

- Persian text (titles, paragraphs, notes, hints, check labels) has no Latin letters,
  so Persian and English never share a line. Code goes in code blocks.
- predict: the code really prints the chosen answer.
- parsons: the lines in the right order pass every check.
- code: the solution passes every check, and the starter code does not.
"""

import contextlib
import io
import re
import sys

from app.practice import Exercise, Part, catalog

LATIN = re.compile(r"[A-Za-z]")


def run(code: str, setup: str = "") -> tuple[dict, str, BaseException | None]:
    """Run code like the phone does: setup first, then my code, capturing what it prints."""
    ns: dict = {"__name__": "__main__"}
    out = io.StringIO()
    error = None
    with contextlib.redirect_stdout(out):
        try:
            if setup:
                exec(setup, ns)
            exec(code, ns)
        except BaseException as exc:  # noqa: BLE001 - we report any failure
            error = exc
    ns["_out"] = out.getvalue()
    return ns, out.getvalue(), error


def checks_pass(ex: Exercise, ns: dict) -> list[bool]:
    results = []
    for check in ex.checks:
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                results.append(bool(eval(check.expr, ns)))
        except Exception:
            results.append(False)
    return results


def persian_only(where: str, text: str, errors: list[str]) -> None:
    if LATIN.search(text):
        errors.append(f"{where}: Latin letters in Persian text: {text[:60]!r}")


def text_parts(where: str, parts: list[Part], errors: list[str]) -> None:
    for part in parts:
        if part.kind != "code":
            persian_only(where, part.text, errors)


def check_exercise(ex: Exercise, errors: list[str]) -> None:
    where = ex.id
    persian_only(where, ex.title, errors)
    text_parts(where, ex.prompt, errors)
    text_parts(where, ex.explain, errors)
    for hint in ex.hints:
        persian_only(where, hint, errors)
    for check in ex.checks:
        persian_only(where, check.label, errors)

    if ex.kind == "predict":
        if len(set(ex.options)) != len(ex.options):
            errors.append(f"{where}: options repeat")
        _, out, error = run(ex.code)
        expected = ex.options[ex.answer]
        if expected == "Error":
            if error is None:
                errors.append(f"{where}: expected an error, code ran fine")
        elif error is not None or out.strip() != expected.strip():
            errors.append(f"{where}: prints {out.strip()!r}, answer is {expected!r} ({error!r})")
    elif ex.kind == "parsons":
        pool = ex.lines + ex.distractors
        if len(set(pool)) != len(pool):
            errors.append(f"{where}: repeated lines confuse the puzzle")
        if not ex.checks:
            errors.append(f"{where}: parsons needs checks")
        ns, _, error = run("\n".join(ex.lines), ex.setup)
        if error is not None or not all(checks_pass(ex, ns)):
            errors.append(f"{where}: lines in order do not pass ({error!r})")
    elif ex.kind == "code":
        if not ex.checks:
            errors.append(f"{where}: code exercise needs checks")
        ns, _, error = run(ex.solution, ex.setup)
        results = checks_pass(ex, ns)
        if error is not None or not all(results):
            errors.append(f"{where}: solution fails {results} ({error!r})")
        ns, _, _ = run(ex.starter, ex.setup)
        if all(checks_pass(ex, ns)):
            errors.append(f"{where}: starter code already passes")


def check_all() -> list[str]:
    errors: list[str] = []
    cat = catalog()
    for level in cat.levels:
        persian_only(f"level {level.n}", level.title + level.summary, errors)
        for topic in level.topics:
            persian_only(topic.id, topic.title + topic.summary, errors)
            text_parts(topic.id, topic.lesson, errors)
            if not topic.exercises:
                errors.append(f"{topic.id}: no exercises")
            for ex in topic.exercises:
                check_exercise(ex, errors)
    return errors


if __name__ == "__main__":
    problems = check_all()
    total = len(catalog().exercises)
    for p in problems:
        print("FAIL", p)
    print(f"{total} exercises, {len(problems)} problems")
    sys.exit(1 if problems else 0)
