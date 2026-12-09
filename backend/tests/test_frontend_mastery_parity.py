"""
The interface's copy of the learner rules matches the API's (#350).

The API decides each concept's band (`mastery_band`, rule ``mastered-v1``) and the interface
shows it. For a record without the API's band (an API from before #350), the interface bands
it with its own copy of the rule in `frontend/lib/mastery.ts`, which must not drift from
`backend/app/student/models.py`. The interface's learner id (`frontend/lib/learner-id.ts`) must
pass the API's `student_id` pattern, or every learner request would fail with 422. The
Playwright stub of the learner endpoints (`frontend/tests/e2e/fixtures.ts`) computes the
API's numbers with the same parameters.

The TypeScript is read as text, as `test_demo_content_check.py` reads the chat starters.
"""

import re
from pathlib import Path
from typing import get_args

import pytest

from backend.app.core.settings import Settings
from backend.app.student import models
from backend.app.student.policy import band
from backend.app.ui_payloads.constraints import DEFAULT_STUDENT_ID, STUDENT_ID_PATTERN

pytestmark = pytest.mark.unit

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
MASTERY_TS = FRONTEND / "lib" / "mastery.ts"
TYPES_TS = FRONTEND / "lib" / "types.ts"
LEARNER_ID_TS = FRONTEND / "lib" / "learner-id.ts"
E2E_FIXTURES_TS = FRONTEND / "tests" / "e2e" / "fixtures.ts"


def _source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _ts_const(source: str, name: str) -> str:
    """The initializer of ``export const NAME ... = <value>;`` (one line)."""
    match = re.search(rf"^export const {name}\b[^=]*= (.+);$", source, re.M)
    assert match is not None, f"{name} not found"
    return match.group(1)


def _ts_number(source: str, name: str) -> float:
    return float(_ts_const(source, name))


def _ts_strings(source: str) -> list[str]:
    return re.findall(r"'([^']*)'", source)


# ---------------------------------------------------------------------------
# frontend/lib/mastery.ts and types.ts against backend/app/student/models.py
# ---------------------------------------------------------------------------


def test_the_initial_mastery_is_the_api_default():
    default = Settings.model_fields["student_initial_mastery"].default

    assert _ts_number(_source(MASTERY_TS), "INITIAL_MASTERY") == default


def test_the_band_thresholds_are_mastered_v1():
    source = _source(MASTERY_TS)

    assert models.MASTERY_BAND_POLICY == "mastered-v1"
    assert _ts_number(source, "MASTERY_MASTERED") == models.MASTERY_MASTERED
    assert _ts_number(source, "MASTERY_IN_PROGRESS") == models.MASTERY_IN_PROGRESS
    assert _ts_number(source, "MASTERED_MIN_ATTEMPTS") == models.MASTERED_MIN_ATTEMPTS
    accuracy = re.fullmatch(r"\[(\d+), (\d+)\]", _ts_const(source, "MASTERED_ACCURACY"))
    assert accuracy is not None
    assert (int(accuracy.group(1)), int(accuracy.group(2))) == models.MASTERED_ACCURACY


def test_the_mirror_compares_the_accuracy_in_integers_like_the_api():
    """`outOf * correct >= needed * attempts`, so 4 of 5 is exactly enough on both sides."""
    source = _source(MASTERY_TS)

    assert "attempts >= MASTERED_MIN_ATTEMPTS" in source
    assert "outOf * correctAttempts >= needed * attempts" in source
    assert "masteryLevel >= MASTERY_MASTERED" in source
    assert models.mastery_band(0.7, 5, 4) == "mastered"
    assert models.mastery_band(0.7, 5, 3) == "in_progress"


def test_the_band_names_are_the_api_band_names():
    api_bands = set(get_args(models.MasteryBand))
    union = re.search(r"^export type MasteryBand = (.+);$", _source(TYPES_TS), re.M)
    assert union is not None
    mirror = re.search(r"const MASTERY_BANDS[^=]*= \[(.*?)\]", _source(MASTERY_TS), re.S)
    assert mirror is not None
    labels = re.search(r"MASTERY_BAND_LABELS[^=]*= \{(.*?)\};", _source(MASTERY_TS), re.S)
    assert labels is not None

    assert set(_ts_strings(union.group(1))) == api_bands
    assert set(_ts_strings(mirror.group(1))) == api_bands
    assert set(re.findall(r"^\s*(\w+):", labels.group(1), re.M)) == api_bands


def test_the_difficulty_mirror_is_band_v1():
    source = _source(MASTERY_TS)
    rule = re.search(r"function targetDifficultyFor\(.*?\n\}", source, re.S)
    assert rule is not None

    assert f"if (mastery < {band.EASY_BELOW}) return 'easy';" in rule.group(0)
    assert f"if (mastery <= {band.MEDIUM_UP_TO}) return 'medium';" in rule.group(0)


# ---------------------------------------------------------------------------
# frontend/lib/learner-id.ts against the API's student_id
# ---------------------------------------------------------------------------


def test_the_learner_id_pattern_is_the_api_pattern():
    pattern = re.search(
        r"^export const LEARNER_ID_PATTERN = /(.+)/;$", _source(LEARNER_ID_TS), re.M
    )
    assert pattern is not None

    assert pattern.group(1) == STUDENT_ID_PATTERN


def test_a_generated_learner_id_passes_the_api_pattern():
    """`l-` and two hex digits per random byte: 34 characters, never the shared "default"."""
    source = _source(LEARNER_ID_TS)
    id_bytes = re.search(r"^const ID_BYTES = (\d+);$", source, re.M)
    assert id_bytes is not None
    assert "return `l-${" in source
    assert ".toString(16).padStart(2, '0')" in source

    generated = "l-" + "f" * (2 * int(id_bytes.group(1)))
    assert len(generated) == 34
    assert re.fullmatch(STUDENT_ID_PATTERN, generated)
    assert generated != DEFAULT_STUDENT_ID


# ---------------------------------------------------------------------------
# The Playwright stub of the learner endpoints
# ---------------------------------------------------------------------------


def test_the_e2e_learner_stub_uses_the_api_parameters():
    source = _source(E2E_FIXTURES_TS)
    bkt = re.search(
        r"^const BKT = \{ transit: ([\d.]+), slip: ([\d.]+), guess: ([\d.]+) \};$", source, re.M
    )
    initial = re.search(r"^const INITIAL_MASTERY = ([\d.]+);$", source, re.M)
    default_learner = re.search(r"^export const API_DEFAULT_STUDENT_ID = '(.+)';$", source, re.M)
    assert bkt is not None
    assert initial is not None
    assert default_learner is not None

    assert float(bkt.group(1)) == models.BKT_PARAMETERS.transit
    assert float(bkt.group(2)) == models.BKT_PARAMETERS.slip
    assert float(bkt.group(3)) == models.BKT_PARAMETERS.guess
    assert float(initial.group(1)) == Settings.model_fields["student_initial_mastery"].default
    assert default_learner.group(1) == DEFAULT_STUDENT_ID
