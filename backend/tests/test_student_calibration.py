"""
Seeded simulation of the mastery estimate for learners who do not improve (#399), and the
"mastered" band (#350).

A simulated learner answers every question right with a fixed probability P: 12 answers on
one concept, applied by ``StudentService._apply_answer`` with BKT on. Under the model's own
slip and guess, a learner who knows the concept with probability L answers right with
probability L * (1 - slip) + (1 - L) * guess, so the level that answers right with
probability P support is

    target(P) = (P - guess) / (1 - slip - guess)

The test asks that the mean mastery level of 400 such learners after 12 answers lies within
0.1 of that level for each P below. The draws come from ``random.Random(399)``, a new one
for each P, so every run sees the same answers.

Mean mastery level after 12 answers, minus the target (the transit is the learning step
added after every answer, wrong ones included):

| P    | target | transit 0.02 (``BKT_PARAMETERS``) | transit 0.1 (until #399) |
| ---- | ------ | --------------------------------- | ------------------------ |
| 0.33 | 0.123  | +0.056                            | +0.218                   |
| 0.5  | 0.385  | -0.004                            | +0.196                   |
| 0.6  | 0.538  | +0.054                            | +0.220                   |
| 0.65 | 0.615  | +0.080                            | +0.212                   |
| 0.8  | 0.846  | +0.082                            | +0.109                   |
| 0.85 | 0.923  | +0.033                            | +0.046                   |

Over the seeds 0 to 99 the largest gap with transit 0.02 was 0.087.

This is a check of the estimator against the model it assumes, with parameters chosen by
this simulation. It says nothing about real learners: the parameters are not fitted to
learner data, and learners who do improve are not simulated.

The band rule ``mastered-v1`` (``backend/app/student/models.py``) needs evidence as well as
a level of 0.7: at least 5 answers, at least 80% of them correct. After 12 answers it marks
1.8% of the P = 0.5 learners and 78% of the P = 0.85 ones; the level alone (0.7 and above,
the interface's rule before it showed this band, #350) would mark 25% and 95%.

#399 also counts the learners shown mastered at least once within the 12 answers. The band
follows the running record, so a learner with a lucky start, such as the demo plan's 4 of
the first 5 answers right, is mastered until later wrong answers take the band away. Here
that happens to 19% of the P = 0.5 learners and 4% of the P = 0.33 ones (at most 24% and 7%
over the seeds 0 to 99); the level alone would mark 63% and 25% at least once.

New names of the learner model are read through the module (``models.BKT_PARAMETERS``), so
on a checkout without them each test fails on its own and the simulation still runs.
"""

import json
import math
import random
import re
from pathlib import Path
from statistics import fmean
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.core.settings import settings
from backend.app.student import models, student_service
from backend.app.student.models import ConceptMastery, StudentProfile
from backend.app.student.quiz_generator import QuizGenerator
from backend.app.student.student_service import StudentService
from backend.app.ui_payloads import quiz as quiz_payloads

pytestmark = pytest.mark.unit

SEED = 399
LEARNERS = 400
ANSWERS = 12
TOLERANCE = 0.1
LEVELS = (0.33, 0.5, 0.6, 0.65, 0.8, 0.85)
CONCEPT = "The Civil War"

# The slip and guess the target is computed with: the model's own
# (test_the_target_uses_the_shipped_slip_and_guess), as in #399's table.
SLIP = 0.1
GUESS = 0.25

DEMO_PLAN = Path(__file__).resolve().parents[2] / "docs" / "demo" / "DEMO_PLAN.md"


@pytest.fixture(autouse=True)
def _bkt_from_the_default_prior(monkeypatch):
    monkeypatch.setattr(settings, "student_bkt_enabled", True)
    monkeypatch.setattr(settings, "student_initial_mastery", 0.3)


def _target(p_correct: float) -> float:
    """The P(known) at which the model predicts a correct answer with probability P."""
    return (p_correct - GUESS) / (1 - SLIP - GUESS)


def _trajectories(p_correct: float) -> list[list[ConceptMastery]]:
    """For each of LEARNERS learners, a copy of the concept record after each answer.

    The service object skips its constructor: ``_apply_answer`` changes the profile it is
    given and never opens the database.
    """
    service = StudentService.__new__(StudentService)
    rng = random.Random(SEED)
    trajectories = []
    for _ in range(LEARNERS):
        profile = StudentProfile(student_id="simulated")
        trajectory = []
        for _ in range(ANSWERS):
            service._apply_answer(profile, CONCEPT, rng.random() < p_correct)
            trajectory.append(profile.mastery_map[CONCEPT].model_copy())
        trajectories.append(trajectory)
    return trajectories


def _simulate(p_correct: float) -> list[ConceptMastery]:
    """The concept records of LEARNERS learners after ANSWERS answers each."""
    return [trajectory[-1] for trajectory in _trajectories(p_correct)]


def _mean_gap(p_correct: float) -> float:
    return fmean(record.mastery_level for record in _simulate(p_correct)) - _target(p_correct)


# ---------------------------------------------------------------------------
# The estimate does not drift upward (#399)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("p_correct", LEVELS)
def test_estimate_tracks_the_bkt_consistent_level(p_correct):
    """After 12 answers the mean estimate is within 0.1 of the level the answers support."""
    gap = _mean_gap(p_correct)

    assert abs(gap) <= TOLERANCE, (
        f"P={p_correct}: mean estimate {_target(p_correct) + gap:.3f}, "
        f"target {_target(p_correct):.3f}"
    )


def test_the_previous_learn_rate_overstates_weak_learners(monkeypatch):
    """The harness sees the bias of #399 when the service runs with the old transit 0.1."""
    monkeypatch.setattr(
        student_service,
        "BKT_PARAMETERS",
        models.BKTParameters(transit=0.1, slip=SLIP, guess=GUESS),
    )

    for p_correct in (0.33, 0.5, 0.6):
        assert _mean_gap(p_correct) > TOLERANCE, p_correct


def test_estimates_separate_average_from_strong_learners():
    """#399 asks the estimate to separate 0.5-0.6 learners from 0.85 ones.

    The mean estimates of P = 0.6 and P = 0.85 lie at most 0.1 closer together than their
    targets (0.538 and 0.923). With transit 0.1 they were 0.759 and 0.969.
    """
    average = fmean(record.mastery_level for record in _simulate(0.6))
    strong = fmean(record.mastery_level for record in _simulate(0.85))

    assert strong - average >= _target(0.85) - _target(0.6) - TOLERANCE


# ---------------------------------------------------------------------------
# "Mastered" needs evidence (#350, #399)
# ---------------------------------------------------------------------------


def test_mastered_needs_evidence():
    """After 12 answers: at most 5% of P = 0.5 learners are mastered, at least 60% at 0.85.

    The level alone (0.7 and above, the interface's rule before #350) marks a quarter of the
    P = 0.5 learners even with the new transit, so the evidence is what keeps them out.
    """
    average = _simulate(0.5)
    strong = _simulate(0.85)

    def share(records: list[ConceptMastery], band: str) -> float:
        return sum(record.mastery_band == band for record in records) / len(records)

    assert share(average, "mastered") <= 0.05
    assert share(strong, "mastered") >= 0.6
    assert sum(record.mastery_level >= 0.7 for record in average) / LEARNERS > 0.2


def test_mastered_at_some_point_needs_a_run_of_good_answers():
    """Mastered at least once within the 12 answers: at most 30% at P = 0.5, 10% at 0.33.

    #399 reports this share too: with transit 0.1 and the level alone it was 93% of these
    P = 0.5 learners. With mastered-v1 it is 19% and 4%, against 63% and 25% for the level
    alone: the band follows the running record, so whoever is mastered had at least 80% of
    their answers right at that moment.
    """

    def mastered(record: ConceptMastery) -> bool:
        return record.mastery_band == "mastered"

    def level_alone(record: ConceptMastery) -> bool:
        return record.mastery_level >= 0.7

    def share_at_some_point(trajectories, judged) -> float:
        return sum(any(map(judged, trajectory)) for trajectory in trajectories) / LEARNERS

    weak, average = _trajectories(0.33), _trajectories(0.5)

    assert share_at_some_point(average, mastered) <= 0.3
    assert share_at_some_point(weak, mastered) <= 0.1
    assert share_at_some_point(average, level_alone) > 0.5
    for trajectory in weak + average:
        for record in filter(mastered, trajectory):
            assert record.attempts >= 5
            assert 5 * record.correct_attempts >= 4 * record.attempts


@pytest.mark.parametrize(
    ("level", "attempts", "correct", "band"),
    [
        (0.99, 4, 4, "in_progress"),  # four answers are not enough, whatever the level
        (0.7, 5, 4, "mastered"),  # every threshold met exactly
        (0.9, 10, 7, "in_progress"),  # 70% correct
        (0.95, 2, 2, "in_progress"),  # two correct answers on a fresh concept (#350)
        (0.69, 5, 5, "in_progress"),
        (math.nextafter(0.7, 0.0), 5, 5, "in_progress"),
        (0.7, 6, 5, "mastered"),  # 83%
        (0.7, 6, 4, "in_progress"),  # 67%
        (1.0, 25, 20, "mastered"),  # 80%
        (1.0, 25, 19, "in_progress"),  # 76%
        (0.4, 0, 0, "in_progress"),
        (math.nextafter(0.4, 0.0), 0, 0, "to_learn"),
        (0.39, 0, 0, "to_learn"),
        (0.1, 20, 20, "to_learn"),  # accuracy without the level
    ],
)
def test_the_band_rule(level, attempts, correct, band):
    """mastered-v1: 5 answers, 80% correct and a level of 0.7; else 0.4 for in progress."""
    record = ConceptMastery(
        concept_name="c", mastery_level=level, attempts=attempts, correct_attempts=correct
    )

    assert models.mastery_band(level, attempts, correct) == band
    assert record.mastery_band == band


def test_the_band_rule_constants():
    assert models.MASTERY_BAND_POLICY == "mastered-v1"
    assert (models.MASTERY_MASTERED, models.MASTERY_IN_PROGRESS) == (0.7, 0.4)
    assert models.MASTERED_MIN_ATTEMPTS == 5
    assert models.MASTERED_ACCURACY == (4, 5)


# ---------------------------------------------------------------------------
# The parameters
# ---------------------------------------------------------------------------


def test_the_target_uses_the_shipped_slip_and_guess():
    assert (models.BKT_PARAMETERS.slip, models.BKT_PARAMETERS.guess) == (SLIP, GUESS)


@pytest.mark.asyncio
async def test_guess_is_one_over_the_option_count():
    """guess is the chance that a blind pick among a delivered question's options is right.

    The generator delivers questions with the options of QUIZ_OPTION_IDS only (it rejects
    others, ``test_quiz_generator.py``) and shuffles them, so the key is on each id about a
    quarter of the time (#348).
    """
    option_ids = quiz_payloads.QUIZ_OPTION_IDS
    question = {
        "text": "Where did the fighting of the American Revolution begin?",
        "options": [{"id": option_id, "text": f"Answer {option_id}"} for option_id in option_ids],
        "correct_option_id": "b",
        "explanation": "It began at Lexington and Concord.",
        "difficulty": "medium",
    }
    chunk = {"id": "c1", "text": "The American Revolution began at Lexington and Concord."}
    with (
        patch("backend.app.student.quiz_generator.get_llm_client") as get_llm_client,
        patch("backend.app.student.quiz_generator.get_retriever") as get_retriever,
    ):
        get_llm_client.return_value = AsyncMock()
        get_llm_client.return_value.generate.return_value = json.dumps(
            {"questions": [question] * 3}
        )
        get_retriever.return_value = MagicMock()
        get_retriever.return_value.retrieve.return_value = [chunk]
        generator = QuizGenerator(subject_id="us_history", rng=random.Random(SEED))
        quiz = await generator.generate_from_topic("The American Revolution", num_questions=3)

    assert option_ids == ("a", "b", "c", "d")
    assert models.BKT_PARAMETERS.guess == 1 / len(option_ids) == 0.25
    for delivered in quiz.questions:
        assert tuple(option.id for option in delivered.options) == option_ids
        assert models.BKT_PARAMETERS.guess == 1 / len(delivered.options)


# ---------------------------------------------------------------------------
# The trace in the demo plan (docs/demo/DEMO_PLAN.md, Step 4)
# ---------------------------------------------------------------------------

_TRACE_LINE = re.compile(
    r"^Answer (\d+) \((correct|incorrect)\): (\d\.\d{3}) → (\d\.\d{3}) "
    r"\| bkt=(\d\.\d{4}) \| difficulty=(easy|medium|hard) \| band=(\w+)$",
    re.M,
)
_CURL_COMMENT = re.compile(r"^# Answer (\d+) \((correct|incorrect)\): (\d\.\d+) -> (\d\.\d+)", re.M)
_CURL_RESPONSE = re.compile(r'^# -> (\{"previous_mastery".*\})$', re.M)


def test_demo_plan_trace_matches_the_estimator(tmp_path):
    """The recorded trace replays answer by answer, for the curl learner ``default``."""
    text = DEMO_PLAN.read_text(encoding="utf-8")
    trace = _TRACE_LINE.findall(text)
    assert [int(number) for number, *_ in trace] == [1, 2, 3, 4, 5]

    service = StudentService(storage_path=tmp_path / "profiles.sqlite3")
    responses = []
    for _, answer, previous, new, bkt, difficulty, band in trace:
        response = service.update_mastery(CONCEPT, correct=answer == "correct")
        responses.append(response)

        assert response.previous_mastery == pytest.approx(float(previous), abs=5e-4)
        assert f"{response.new_mastery:.3f}" == new
        assert f"{response.bkt_p_known:.4f}" == bkt
        assert response.target_difficulty == difficulty
        assert response.mastery_band == band

    # The comments of the curl block and its sample response say the same
    comments = _CURL_COMMENT.findall(text)
    assert [int(number) for number, *_ in comments] == [1, 2, 3, 4, 5]
    for comment, line, response in zip(comments, trace, responses, strict=True):
        number, answer, previous, new = comment
        assert answer == line[1], number
        assert float(previous) == pytest.approx(response.previous_mastery, abs=5e-3), number
        assert float(new) == pytest.approx(response.new_mastery, abs=5e-4), number
    (sample,) = _CURL_RESPONSE.findall(text)
    assert json.loads(sample).items() <= responses[0].model_dump().items()
