"""Python practice: content, review steps, levels and the pages."""

import json
import re
from datetime import date, timedelta

from app import clock, practice
from app.models import ExerciseProgress
from scripts.check_content import check_all

TODAY = date(2030, 1, 7)


def test_every_exercise_passes_its_own_checks_and_text_is_persian_only():
    assert check_all() == []


def test_catalog_has_levels_topics_and_three_kinds():
    cat = practice.catalog()
    assert [lv.n for lv in cat.levels] == [1, 2, 3, 4, 5]
    assert len(cat.levels[0].topics) >= 8
    assert {e.kind for e in cat.exercises.values()} == {"predict", "parsons", "code"}


def test_first_try_success_needs_no_review(db):
    prog = practice.record_attempt(db, "variables-predict", True, "", TODAY)
    assert prog.solved and prog.due is None


def test_mistake_comes_back_for_review_with_growing_gaps(db):
    ex = "lists-code"
    practice.record_attempt(db, ex, False, "x", TODAY)
    prog = practice.record_attempt(db, ex, True, "y", TODAY)
    assert prog.due == TODAY + timedelta(days=1)
    day = prog.due
    gaps = []
    for _ in range(4):
        prog = practice.record_attempt(db, ex, True, "", day)
        if prog.due is None:
            break
        gaps.append((prog.due - day).days)
        day = prog.due
    assert gaps == [3, 7, 21]
    assert prog.due is None  # learned


def test_forgetting_a_solved_exercise_restarts_review(db):
    practice.record_attempt(db, "loops-code", True, "", TODAY)
    prog = practice.record_attempt(db, "loops-code", False, "", TODAY)
    assert prog.due == TODAY + timedelta(days=1)
    assert [e.id for e in practice.due_reviews(db, TODAY + timedelta(days=1))] == ["loops-code"]


def test_level_two_opens_after_sixty_percent_of_level_one(db):
    states = practice.level_states(db, start_level=1, unlock_all=False)
    assert states[0].unlocked and not states[1].unlocked
    level1 = practice.catalog().levels[0].exercise_ids
    for ex_id in level1[: int(len(level1) * 0.6) + 1]:
        db.add(ExerciseProgress(exercise_id=ex_id, solved=True, attempts=1, fails=0, box=0))
    db.commit()
    states = practice.level_states(db, start_level=1, unlock_all=False)
    assert states[1].unlocked
    assert not states[2].unlocked  # coming soon: no exercises yet


def test_next_exercise_prefers_reviews(db):
    states = practice.level_states(db, 1, False)
    first, review = practice.next_exercise(db, states, TODAY)
    assert first.id == "variables-predict" and not review
    practice.record_attempt(db, "dicts-code", False, "", TODAY)
    practice.record_attempt(db, "dicts-code", True, "", TODAY)
    nxt, review = practice.next_exercise(db, states, TODAY + timedelta(days=1))
    assert nxt.id == "dicts-code" and review


def test_streak_counts_days_in_a_row(db, settings):
    from datetime import datetime

    from app.models import Attempt

    tz = clock.tz()
    for days_ago in (0, 1, 2, 4):
        moment = datetime.combine(TODAY - timedelta(days=days_ago), datetime.min.time(), tzinfo=tz).replace(hour=12)
        db.add(Attempt(exercise_id="variables-predict", passed=True, created_at=moment))
    db.commit()
    assert practice.streak(db, tz, TODAY) == 3


def test_practice_pages(auth):
    overview = auth.get("/app/practice")
    assert overview.status_code == 200 and "مسیر یادگیری" in overview.text
    topic = auth.get("/app/practice/topic/variables")
    assert "متغیر" in topic.text and "تمرین‌ها" in topic.text
    page = auth.get("/app/practice/x/variables-code")
    data = json.loads(re.search(r'id="ex-data">(.*?)</script>', page.text, re.S).group(1))
    assert data["kind"] == "code" and data["checks"]
    assert auth.get("/app/practice/x/nope").status_code == 404


def test_attempt_endpoint_records_progress(auth, db):
    res = auth.post("/app/practice/x/variables-predict/attempt", json={"passed": True})
    assert res.status_code == 200
    assert res.json()["solved"] is True
    assert db.get(ExerciseProgress, "variables-predict").solved
    assert auth.post("/app/practice/x/nope/attempt", json={"passed": True}).status_code == 404
