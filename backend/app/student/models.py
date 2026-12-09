"""
Student profile and mastery models for adaptive learning.

These models track student proficiency levels per concept
and enable personalized quiz difficulty targeting.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, Field

from backend.app.core.settings import settings
from backend.app.student.policy import (
    DecisionContext,
    DecisionRecord,
    LearnerState,
    difficulty_of,
    get_policy,
)
from backend.app.ui_payloads.decisions import DecisionRecordPayload
from backend.app.ui_payloads.quiz import QUIZ_OPTION_IDS

DIFFICULTY_POLICY = "band-v1"
"""Registry key of the policy that chooses the target difficulty."""


@dataclass(frozen=True)
class BKTParameters:
    """The fixed parameters of the Bayesian Knowledge Tracing update."""

    transit: float
    """P(T): the chance that one attempt teaches the concept (the learning step)."""
    slip: float
    """P(S): the chance of a wrong answer although the concept is known."""
    guess: float
    """P(G): the chance of a right answer although the concept is not known."""


BKT_PARAMETERS: Final = BKTParameters(transit=0.02, slip=0.1, guess=1 / len(QUIZ_OPTION_IDS))
"""
The parameters of every BKT update (#399). They are not stored with the learner.

- guess is one over the number of options of a delivered question (``QUIZ_OPTION_IDS``):
  the quiz generator rejects questions with other options and shuffles them (#348), so a
  blind guess is right one time in four.
- transit 0.02 was chosen by simulation, not fitted to learner data. For simulated learners
  who answer right with a fixed probability P from 0.33 to 0.85, the mean estimate after 12
  answers stays within 0.1 of the level those answers support,
  (P - guess) / (1 - slip - guess) (``backend/tests/test_student_calibration.py``). With
  transit 0.1 the learning step after every answer, wrong ones included, overstated those
  learners by about 0.2.
"""

MASTERY_BAND_POLICY: Final = "mastered-v1"
"""Name of the rule in ``mastery_band``: the band a profile reports for a concept."""
MASTERY_MASTERED: Final = 0.7
"""Mastery level that "mastered" needs, besides the evidence below."""
MASTERY_IN_PROGRESS: Final = 0.4
"""Mastery level from which a concept is "in_progress"; below it, "to_learn"."""
MASTERED_MIN_ATTEMPTS: Final = 5
"""Answers on a concept that "mastered" needs at least."""
MASTERED_ACCURACY: Final = (4, 5)
"""Share of correct answers that "mastered" needs at least: 4 of every 5 (80%)."""

MasteryBand = Literal["mastered", "in_progress", "to_learn"]


def mastery_band(level: float, attempts: int, correct_attempts: int) -> MasteryBand:
    """
    The band of a concept under ``mastered-v1``, decided on the server (#350, #399).

    - "mastered": at least ``MASTERED_MIN_ATTEMPTS`` (5) answers, at least 80% of them
      correct, and a mastery level of at least ``MASTERY_MASTERED`` (0.7). The level alone is
      not enough: two correct answers from the initial 0.3 reach 0.85.
    - "in_progress": a mastery level of at least ``MASTERY_IN_PROGRESS`` (0.4).
    - "to_learn": anything else.

    The accuracy is compared in integers (5 * correct >= 4 * attempts), so 4 of 5 counts.
    """
    needed, out_of = MASTERED_ACCURACY
    if (
        attempts >= MASTERED_MIN_ATTEMPTS
        and out_of * correct_attempts >= needed * attempts
        and level >= MASTERY_MASTERED
    ):
        return "mastered"
    if level >= MASTERY_IN_PROGRESS:
        return "in_progress"
    return "to_learn"


class ConceptMastery(BaseModel):
    """
    Mastery level for a single concept.

    Rows stored before #399 also carry ``bkt_p_transit``, ``bkt_p_slip`` and
    ``bkt_p_guess``. They are ignored on load (every update uses ``BKT_PARAMETERS``) and
    dropped on the next write.
    """

    concept_name: str = Field(..., max_length=200)
    mastery_level: float = Field(default=0.3, ge=0.0, le=1.0)
    attempts: int = 0
    correct_attempts: int = 0
    last_assessed: datetime | None = None

    # BKT (Bayesian Knowledge Tracing): P(known), set by the first BKT update
    bkt_p_known: float | None = None

    @property
    def accuracy(self) -> float:
        """Calculate accuracy rate for this concept."""
        if self.attempts == 0:
            return 0.0
        return self.correct_attempts / self.attempts

    @property
    def mastery_band(self) -> MasteryBand:
        """The band of this concept under ``mastered-v1`` (``mastery_band``)."""
        return mastery_band(self.mastery_level, self.attempts, self.correct_attempts)


class StudentProfile(BaseModel):
    """Complete student profile with mastery tracking."""

    student_id: str = "default"
    mastery_map: dict[str, ConceptMastery] = Field(default_factory=dict)
    overall_ability: float = Field(default=0.3, ge=0.0, le=1.0)
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)

    def get_mastery(self, concept: str) -> float:
        """Get mastery level for a concept (STUDENT_INITIAL_MASTERY if it has no history)."""
        if concept in self.mastery_map:
            return self.mastery_map[concept].mastery_level
        return settings.student_initial_mastery

    def learner_state(self, concept: str) -> LearnerState:
        """
        The view of this learner that a policy gets for one concept.

        It holds the mastery level stored for the concept (nothing if the concept has no
        history) and the initial mastery (STUDENT_INITIAL_MASTERY). No other field of the
        profile is in it: no attempts, dates or BKT values, and no other concept's mastery.
        """
        record = self.mastery_map.get(concept)
        mastery = {} if record is None else {concept: record.mastery_level}
        return LearnerState(mastery=mastery, initial_mastery=settings.student_initial_mastery)

    def decide_difficulty(self, concept: str) -> DecisionRecord:
        """The target-difficulty decision for a concept, as the policy's decision record."""
        policy = get_policy(DIFFICULTY_POLICY)
        return policy.decide(self.learner_state(concept), DecisionContext(concept=concept))

    def get_target_difficulty(self, concept: str) -> Literal["easy", "medium", "hard"]:
        """
        Determine target difficulty based on mastery level.

        A shim: it returns the action of ``decide_difficulty``. The rule is the policy
        band-v1 (``backend/app/student/policy/band.py``):
        - mastery < 0.4 -> "easy" questions
        - mastery 0.4-0.7 -> "medium" questions
        - mastery > 0.7 -> "hard" questions
        """
        return difficulty_of(self.decide_difficulty(concept))


class MasteryUpdate(BaseModel):
    """Request model for updating mastery after an answer."""

    concept: str = Field(..., min_length=1, max_length=200)
    correct: bool
    subject: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Subject whose knowledge graph must contain the concept when concept "
            "validation is enabled (defaults to the default subject)"
        ),
    )


class MasteryUpdateResponse(BaseModel):
    """Response model for mastery update."""

    concept: str
    previous_mastery: float
    new_mastery: float
    target_difficulty: Literal["easy", "medium", "hard"]
    total_attempts: int
    bkt_p_known: float | None = None
    correct_attempts: int = Field(default=0, description="Correct answers among total_attempts")
    mastery_band: MasteryBand = Field(
        default="to_learn",
        description="The concept's band after this answer (rule mastered-v1)",
    )


class ConceptProgress(BaseModel):
    """One concept of a learner profile: the estimate, the answers it rests on, the band."""

    mastery_level: float
    attempts: int
    correct_attempts: int
    mastery_band: MasteryBand


class StudentProfileResponse(BaseModel):
    """API response model for student profile."""

    student_id: str
    overall_ability: float
    mastery_levels: dict[str, float]
    updated_at: datetime
    concepts: dict[str, ConceptProgress] = Field(
        default_factory=dict,
        description=(
            "Per tracked concept: the mastery level, the answers and correct answers it rests "
            "on, and the band (rule mastered-v1)"
        ),
    )


class TargetDifficultyResponse(BaseModel):
    """Response model for difficulty targeting."""

    concept: str
    mastery_level: float
    target_difficulty: Literal["easy", "medium", "hard"]
    decision: DecisionRecordPayload | None = Field(
        default=None,
        description=(
            "The decision record behind target_difficulty: the policy, its action and the "
            "inputs it read"
        ),
    )
