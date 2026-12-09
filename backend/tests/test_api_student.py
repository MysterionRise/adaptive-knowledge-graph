"""
Route tests for the /student/* endpoints.

The student service is mocked; these tests cover request validation, the service
calls the routes make, and error handling. ``real_student_service`` serves a real
StudentService on a temporary SQLite file where a test needs what the service returns.
"""

import re
from dataclasses import asdict
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from backend.app.core.settings import settings
from backend.app.main import app
from backend.app.student import models
from backend.app.student.models import (
    MasteryUpdateResponse,
    StudentProfileResponse,
    TargetDifficultyResponse,
)
from backend.app.student.student_service import StudentService

INVALID_STUDENT_IDS = ["", "has space", "../../etc/passwd", "a" * 65, "semi;colon", "émile"]


@pytest.fixture
def student_service():
    service = MagicMock()
    with patch("backend.app.api.routes.quiz.get_student_service", return_value=service):
        yield service


@pytest.fixture
def real_student_service(tmp_path, monkeypatch):
    """A real StudentService on a temporary SQLite file, with BKT on (the default)."""
    monkeypatch.setattr(settings, "student_bkt_enabled", True)
    service = StudentService(storage_path=tmp_path / "profiles.sqlite3")
    with patch("backend.app.api.routes.quiz.get_student_service", return_value=service):
        yield service


def _description(path: str, method: str) -> str:
    """The OpenAPI description of an operation, with its line breaks as single spaces."""
    return " ".join(app.openapi()["paths"][path][method]["description"].split())


def _profile(student_id: str = "default", **mastery: float) -> StudentProfileResponse:
    return StudentProfileResponse(
        student_id=student_id,
        overall_ability=0.3,
        mastery_levels=mastery,
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


@pytest.mark.unit
class TestUpdateMasteryEndpoint:
    """Tests for POST /api/v1/student/mastery."""

    def test_update_mastery_returns_bkt_result(self, client, student_service):
        student_service.update_mastery.return_value = MasteryUpdateResponse(
            concept="Photosynthesis",
            previous_mastery=0.3,
            new_mastery=0.484,
            target_difficulty="medium",
            total_attempts=1,
            bkt_p_known=0.4839,
            correct_attempts=1,
            mastery_band="in_progress",
        )

        response = client.post(
            "/api/v1/student/mastery",
            params={"student_id": "learner-1.a"},
            json={"concept": "  Photosynthesis  ", "correct": True},
        )

        assert response.status_code == 200
        assert response.json() == {
            "concept": "Photosynthesis",
            "previous_mastery": 0.3,
            "new_mastery": 0.484,
            "target_difficulty": "medium",
            "total_attempts": 1,
            "bkt_p_known": 0.4839,
            # Added with #350/#399: the answers behind the estimate and the server's band
            "correct_attempts": 1,
            "mastery_band": "in_progress",
        }
        student_service.update_mastery.assert_called_once_with(
            concept="Photosynthesis", correct=True, student_id="learner-1.a"
        )

    def test_update_mastery_defaults_to_default_student(self, client, student_service):
        student_service.update_mastery.return_value = MasteryUpdateResponse(
            concept="Tariffs",
            previous_mastery=0.3,
            new_mastery=0.2,
            target_difficulty="easy",
            total_attempts=1,
            bkt_p_known=None,
        )

        response = client.post(
            "/api/v1/student/mastery", json={"concept": "Tariffs", "correct": False}
        )

        assert response.status_code == 200
        student_service.update_mastery.assert_called_once_with(
            concept="Tariffs", correct=False, student_id="default"
        )

    @pytest.mark.parametrize("concept", ["", "   ", "x" * 201])
    def test_update_mastery_rejects_invalid_concept(self, client, student_service, concept):
        response = client.post(
            "/api/v1/student/mastery", json={"concept": concept, "correct": True}
        )

        assert response.status_code == 422
        student_service.update_mastery.assert_not_called()

    def test_update_mastery_requires_correct_flag(self, client, student_service):
        response = client.post("/api/v1/student/mastery", json={"concept": "Tariffs"})

        assert response.status_code == 422
        student_service.update_mastery.assert_not_called()

    @pytest.mark.parametrize("student_id", INVALID_STUDENT_IDS)
    def test_update_mastery_rejects_invalid_student_id(self, client, student_service, student_id):
        response = client.post(
            "/api/v1/student/mastery",
            params={"student_id": student_id},
            json={"concept": "Tariffs", "correct": True},
        )

        assert response.status_code == 422
        student_service.update_mastery.assert_not_called()

    def test_update_mastery_failure_is_500_without_details(self, client, student_service):
        student_service.update_mastery.side_effect = RuntimeError(
            "disk I/O error at /srv/private/student_profiles.sqlite3"
        )

        response = client.post(
            "/api/v1/student/mastery", json={"concept": "Tariffs", "correct": True}
        )

        assert response.status_code == 500
        assert response.json() == {"detail": "An internal error occurred"}

    def test_docs_describe_bkt_update(self):
        operation = app.openapi()["paths"]["/api/v1/student/mastery"]["post"]

        assert "Bayesian Knowledge Tracing" in operation["description"]
        assert {"401", "422", "429"} <= set(operation["responses"])

    def test_docs_state_the_bkt_constants(self):
        """The description gives the parameters in use and the real range (#350, #399).

        It said transit 0.1 and a mastery range of [0.1, 1.0]; in BKT mode the level stays
        at or below 0.99, and [0.1, 1.0] is the range of the linear mode only.
        """
        description = _description("/api/v1/student/mastery", "post")

        for name, value in asdict(models.BKT_PARAMETERS).items():
            assert f"{name} {value:g}" in description, name
        assert re.findall(r"transit [\d.]+", description) == ["transit 0.02"]
        assert "it lies in [0.1, 0.99]" in description
        assert description.count("[0.1, 1.0]") == 1
        assert "With BKT disabled" in description.split("[0.1, 1.0]")[0]

    def test_docs_state_the_mastered_rule(self):
        description = _description("/api/v1/student/mastery", "post")
        correct, of_answers = models.MASTERED_ACCURACY

        assert models.MASTERY_BAND_POLICY in description
        assert f"at least {models.MASTERED_MIN_ATTEMPTS} answers" in description
        assert f"at least {100 * correct // of_answers}% of them correct" in description
        assert f"a mastery level of at least {models.MASTERY_MASTERED}" in description
        assert f"a level of at least {models.MASTERY_IN_PROGRESS}" in description

    def test_answers_report_their_evidence_and_band(self, client, real_student_service):
        """Two correct answers on a fresh concept are not "mastered" (#350).

        The level reaches 0.85, above the 0.7 that the interface called "Mastered"; the band
        waits for 5 answers, 80% of them correct.
        """
        bodies = []
        for correct in (True, True, True, False, True):
            response = client.post(
                "/api/v1/student/mastery",
                params={"student_id": "learner_350"},
                json={"concept": "Tariffs", "correct": correct},
            )
            assert response.status_code == 200, response.text
            bodies.append(response.json())

        assert [body["new_mastery"] for body in bodies] == [0.615, 0.855, 0.956, 0.748, 0.916]
        assert [body["total_attempts"] for body in bodies] == [1, 2, 3, 4, 5]
        assert [body["correct_attempts"] for body in bodies] == [1, 2, 3, 3, 4]
        assert [body["mastery_band"] for body in bodies] == ["in_progress"] * 4 + ["mastered"]


@pytest.mark.unit
class TestResetProfileEndpoint:
    """Tests for POST /api/v1/student/reset."""

    def test_reset_profile(self, client, student_service):
        student_service.reset_profile.return_value = _profile("learner_1")

        response = client.post("/api/v1/student/reset", params={"student_id": "learner_1"})

        assert response.status_code == 200
        assert response.json()["student_id"] == "learner_1"
        assert response.json()["mastery_levels"] == {}
        student_service.reset_profile.assert_called_once_with("learner_1")

    def test_reset_defaults_to_default_student(self, client, student_service):
        student_service.reset_profile.return_value = _profile()

        response = client.post("/api/v1/student/reset")

        assert response.status_code == 200
        student_service.reset_profile.assert_called_once_with("default")

    @pytest.mark.parametrize("student_id", INVALID_STUDENT_IDS)
    def test_reset_rejects_invalid_student_id(self, client, student_service, student_id):
        response = client.post("/api/v1/student/reset", params={"student_id": student_id})

        assert response.status_code == 422
        student_service.reset_profile.assert_not_called()

    def test_reset_failure_is_500(self, client, student_service):
        student_service.reset_profile.side_effect = RuntimeError("database is locked")

        response = client.post("/api/v1/student/reset")

        assert response.status_code == 500
        assert response.json() == {"detail": "An internal error occurred"}


@pytest.mark.unit
class TestReadStudentEndpoints:
    """Tests for the read-only student endpoints."""

    def test_profile_passes_student_id(self, client, student_service):
        student_service.get_profile_response.return_value = _profile("learner_1", Tariffs=0.6)

        response = client.get("/api/v1/student/profile", params={"student_id": "learner_1"})

        assert response.status_code == 200
        assert response.json()["mastery_levels"] == {"Tariffs": 0.6}
        student_service.get_profile_response.assert_called_once_with("learner_1")

    def test_profile_returns_attempt_counts_per_concept(self, client, real_student_service):
        """#350: each concept comes with the answers its level rests on, and its band."""
        answers = {"Tariffs": (True, False, True), "Trade": (True, True)}
        for concept, results in answers.items():
            for correct in results:
                response = client.post(
                    "/api/v1/student/mastery",
                    params={"student_id": "learner_350"},
                    json={"concept": concept, "correct": correct},
                )
                assert response.status_code == 200, response.text

        response = client.get("/api/v1/student/profile", params={"student_id": "learner_350"})

        assert response.status_code == 200
        body = response.json()
        concepts = body["concepts"]
        levels = {concept: progress.pop("mastery_level") for concept, progress in concepts.items()}
        assert levels == body["mastery_levels"]
        assert concepts == {
            "Tariffs": {"attempts": 3, "correct_attempts": 2, "mastery_band": "in_progress"},
            "Trade": {"attempts": 2, "correct_attempts": 2, "mastery_band": "in_progress"},
        }
        assert body["mastery_levels"]["Trade"] > 0.7  # the level alone is not enough

    def test_profile_shows_the_level_the_answer_reply_showed(self, client, real_student_service):
        """After one correct answer the reply says 0.615; a reload must not say 0.6146.

        The reply to an answer rounds the level to 3 places. The profile sent it unrounded,
        so the interface showed 62% right after the answer and 61% after a reload (#350).
        """
        reply = client.post(
            "/api/v1/student/mastery",
            params={"student_id": "learner_rounding"},
            json={"concept": "Tariffs", "correct": True},
        )
        assert reply.status_code == 200, reply.text

        profile = client.get("/api/v1/student/profile", params={"student_id": "learner_rounding"})

        assert profile.status_code == 200
        body = profile.json()
        assert reply.json()["new_mastery"] == 0.615
        assert body["mastery_levels"]["Tariffs"] == reply.json()["new_mastery"]
        assert body["concepts"]["Tariffs"]["mastery_level"] == reply.json()["new_mastery"]

    def test_profile_of_a_new_learner_has_no_concepts(self, client, real_student_service):
        response = client.get("/api/v1/student/profile", params={"student_id": "nobody"})

        assert response.status_code == 200
        assert response.json()["concepts"] == {}
        assert response.json()["mastery_levels"] == {}

    def test_profile_docs_describe_the_concepts(self):
        description = _description("/api/v1/student/profile", "get")

        for field in ("`concepts`", "`attempts`", "`correct_attempts`", "`mastery_band`"):
            assert field in description, field

    @pytest.mark.parametrize("student_id", INVALID_STUDENT_IDS)
    def test_profile_rejects_invalid_student_id(self, client, student_service, student_id):
        response = client.get("/api/v1/student/profile", params={"student_id": student_id})

        assert response.status_code == 422
        student_service.get_profile_response.assert_not_called()

    def test_target_difficulty_trims_concept(self, client, student_service):
        student_service.get_target_difficulty.return_value = TargetDifficultyResponse(
            concept="Tariffs", mastery_level=0.8, target_difficulty="hard"
        )

        response = client.get("/api/v1/student/target-difficulty", params={"concept": "  Tariffs "})

        assert response.status_code == 200
        assert response.json()["target_difficulty"] == "hard"
        student_service.get_target_difficulty.assert_called_once_with("Tariffs", "default")

    @pytest.mark.parametrize("params", [{}, {"concept": "   "}, {"concept": "x" * 201}])
    def test_target_difficulty_requires_valid_concept(self, client, student_service, params):
        response = client.get("/api/v1/student/target-difficulty", params=params)

        assert response.status_code == 422
        student_service.get_target_difficulty.assert_not_called()

    def test_all_difficulties(self, client, student_service):
        student_service.get_all_target_difficulties.return_value = {"Tariffs": "medium"}

        response = client.get(
            "/api/v1/student/all-difficulties", params={"student_id": "learner_1"}
        )

        assert response.status_code == 200
        assert response.json() == {"Tariffs": "medium"}
        student_service.get_all_target_difficulties.assert_called_once_with("learner_1")

    def test_all_difficulties_rejects_invalid_student_id(self, client, student_service):
        response = client.get(
            "/api/v1/student/all-difficulties", params={"student_id": "not valid"}
        )

        assert response.status_code == 422
        student_service.get_all_target_difficulties.assert_not_called()
