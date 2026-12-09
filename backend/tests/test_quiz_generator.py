"""
Tests for the quiz generator module.

Tests cover:
- Difficulty parsing and score-to-label conversion
- JSON response cleaning (markdown blocks)
- System/user prompt construction with difficulty targeting
- Full quiz generation flow with mocked LLM and retriever
- Edge cases: no content, LLM failure, invalid JSON
- The topic in the prompt and the topic floor on the retrieved chunks (#347)
- The option shuffle and where the correct answer lands (#348)
- The prompt rule against references to an unseen text or to option letters (#349)
- Every delivered question has the options of QUIZ_OPTION_IDS (#399)
"""

import json
import random
from collections import Counter
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.core.exceptions import ContentNotFoundError, QuizGenerationError


def _make_generator(rng=None):
    """Create a QuizGenerator with mocked dependencies (and an optional seeded rng)."""
    with (
        patch("backend.app.student.quiz_generator.get_llm_client") as mock_llm,
        patch("backend.app.student.quiz_generator.get_retriever") as mock_retriever,
    ):
        from backend.app.student.quiz_generator import QuizGenerator

        mock_llm_instance = AsyncMock()
        mock_llm.return_value = mock_llm_instance

        mock_retriever_instance = MagicMock()
        mock_retriever.return_value = mock_retriever_instance

        gen = QuizGenerator(subject_id="us_history", rng=rng)
        return gen, mock_llm_instance, mock_retriever_instance


@pytest.mark.unit
class TestParseDifficulty:
    """Tests for _parse_difficulty method."""

    def _generator(self):
        gen, _, _ = _make_generator()
        return gen

    def test_easy(self):
        gen = self._generator()
        level, score = gen._parse_difficulty("easy")
        assert level == "easy"
        assert score == 0.25

    def test_medium(self):
        gen = self._generator()
        level, score = gen._parse_difficulty("medium")
        assert level == "medium"
        assert score == 0.5

    def test_hard(self):
        gen = self._generator()
        level, score = gen._parse_difficulty("hard")
        assert level == "hard"
        assert score == 0.75

    def test_case_insensitive(self):
        gen = self._generator()
        level, score = gen._parse_difficulty("  HARD  ")
        assert level == "hard"
        assert score == 0.75

    def test_unknown_defaults_to_medium(self):
        gen = self._generator()
        level, score = gen._parse_difficulty("expert")
        assert level == "medium"
        assert score == 0.5


@pytest.mark.unit
class TestScoreToDifficulty:
    """Tests for _score_to_difficulty method."""

    def _generator(self):
        gen, _, _ = _make_generator()
        return gen

    def test_easy_range(self):
        gen = self._generator()
        assert gen._score_to_difficulty(0.0) == "easy"
        assert gen._score_to_difficulty(0.2) == "easy"
        assert gen._score_to_difficulty(0.34) == "easy"

    def test_medium_range(self):
        gen = self._generator()
        assert gen._score_to_difficulty(0.35) == "medium"
        assert gen._score_to_difficulty(0.5) == "medium"
        assert gen._score_to_difficulty(0.64) == "medium"

    def test_hard_range(self):
        gen = self._generator()
        assert gen._score_to_difficulty(0.65) == "hard"
        assert gen._score_to_difficulty(0.9) == "hard"
        assert gen._score_to_difficulty(1.0) == "hard"


@pytest.mark.unit
class TestCleanJsonResponse:
    """Tests for _clean_json_response method."""

    def _generator(self):
        gen, _, _ = _make_generator()
        return gen

    def test_plain_json(self):
        gen = self._generator()
        raw = '{"questions": []}'
        assert gen._clean_json_response(raw) == '{"questions": []}'

    def test_json_markdown_block(self):
        gen = self._generator()
        raw = '```json\n{"questions": []}\n```'
        assert gen._clean_json_response(raw) == '{"questions": []}'

    def test_generic_markdown_block(self):
        gen = self._generator()
        raw = '```\n{"questions": []}\n```'
        assert gen._clean_json_response(raw) == '{"questions": []}'

    def test_whitespace_stripping(self):
        gen = self._generator()
        raw = '  {"questions": []}  '
        assert gen._clean_json_response(raw) == '{"questions": []}'

    def test_surrounding_text(self):
        gen = self._generator()
        raw = 'Here is the JSON:\n```json\n{"questions": []}\n```\nDone.'
        assert gen._clean_json_response(raw) == '{"questions": []}'


@pytest.mark.unit
class TestBuildPrompts:
    """Tests for prompt construction."""

    def _generator(self):
        gen, _, _ = _make_generator()
        return gen

    def test_system_prompt_no_target(self):
        gen = self._generator()
        prompt = gen._build_system_prompt()
        assert "educator" in prompt
        assert "students learn" in prompt
        assert "certification" not in prompt.lower()
        assert "difficulty_score" in prompt

    def test_system_prompt_easy(self):
        gen = self._generator()
        prompt = gen._build_system_prompt(target_difficulty="easy")
        assert "EASY" in prompt
        assert "0.1 and 0.3" in prompt

    def test_system_prompt_hard(self):
        gen = self._generator()
        prompt = gen._build_system_prompt(target_difficulty="hard")
        assert "HARD" in prompt
        assert "synthesis" in prompt.lower()

    def test_user_prompt_with_target(self):
        gen = self._generator()
        prompt = gen._build_user_prompt(
            3, "Sample context text", target_difficulty="medium", topic="Sample"
        )
        assert "3 multiple-choice" in prompt
        assert "MEDIUM" in prompt
        assert "Sample context text" in prompt

    def test_user_prompt_without_target(self):
        gen = self._generator()
        prompt = gen._build_user_prompt(5, "Sample context text", topic="Sample")
        assert "5 multiple-choice" in prompt
        assert "varying difficulty" in prompt


@pytest.mark.unit
class TestGenerateFromTopic:
    """Tests for the full quiz generation flow."""

    @pytest.mark.asyncio
    async def test_success_with_llm_scores(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "The American Revolution began in 1775.", "id": "chunk_1"},
        ]
        llm_response = json.dumps(
            {
                "questions": [
                    {
                        "text": "When did the American Revolution begin?",
                        "options": [
                            {"id": "a", "text": "1775"},
                            {"id": "b", "text": "1776"},
                            {"id": "c", "text": "1774"},
                            {"id": "d", "text": "1777"},
                        ],
                        "correct_option_id": "a",
                        "explanation": "It began in 1775.",
                        "difficulty": "easy",
                        "difficulty_score": 0.2,
                    }
                ]
            }
        )
        mock_llm.generate.return_value = llm_response

        quiz = await gen.generate_from_topic("American Revolution", num_questions=1)

        assert quiz.title == "Assessment: American Revolution"
        assert len(quiz.questions) == 1
        assert quiz.questions[0].difficulty == "easy"
        assert quiz.questions[0].difficulty_score == 0.2
        assert quiz.questions[0].source_chunk_id == "chunk_1"
        assert quiz.questions[0].related_concept == "American Revolution"
        assert quiz.average_difficulty == 0.2

    @pytest.mark.asyncio
    async def test_success_without_llm_scores(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "The Constitution was ratified in 1788.", "id": "chunk_2"},
        ]
        llm_response = json.dumps(
            {
                "questions": [
                    {
                        "text": "When was the Constitution ratified?",
                        "options": [
                            {"id": "a", "text": "1788"},
                            {"id": "b", "text": "1789"},
                            {"id": "c", "text": "1787"},
                            {"id": "d", "text": "1790"},
                        ],
                        "correct_option_id": "a",
                        "explanation": "Ratified in 1788.",
                        "difficulty": "hard",
                    }
                ]
            }
        )
        mock_llm.generate.return_value = llm_response

        quiz = await gen.generate_from_topic("Constitution")
        assert quiz.questions[0].difficulty == "hard"
        assert quiz.questions[0].difficulty_score == 0.75

    @pytest.mark.asyncio
    async def test_no_content_raises_content_not_found(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = []

        with pytest.raises(ContentNotFoundError, match="No content found"):
            await gen.generate_from_topic("Unknown Topic")
        mock_llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_skips_a_further_reading_bibliography(self):
        """A bibliography matches the topic through book titles; the quiz uses teaching text."""
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {
                "text": "Wood, Gordon S. The Radicalism of the American Revolution. 1992.",
                "id": "chunk_bib",
                "section": "Further Reading",
            },
            {
                "text": "The American Revolution began in 1775.",
                "id": "chunk_1",
                "section": "The Road to Independence",
            },
        ]
        mock_llm.generate.return_value = json.dumps(
            {
                "questions": [
                    {
                        "text": "When did the American Revolution begin?",
                        "options": [
                            {"id": "a", "text": "1775"},
                            {"id": "b", "text": "1776"},
                            {"id": "c", "text": "1774"},
                            {"id": "d", "text": "1777"},
                        ],
                        "correct_option_id": "a",
                        "explanation": "It began in 1775.",
                        "difficulty": "easy",
                    }
                ]
            }
        )

        quiz = await gen.generate_from_topic("The American Revolution", num_questions=1)

        prompt = mock_llm.generate.await_args.kwargs["prompt"]
        assert "The American Revolution began in 1775." in prompt
        assert "Gordon S." not in prompt
        assert quiz.questions[0].source_chunk_id == "chunk_1"

    @pytest.mark.asyncio
    async def test_only_reference_sections_raises_content_not_found(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Wood, Gordon S. ...", "id": "chunk_bib", "section": "Further Reading"},
        ]

        with pytest.raises(ContentNotFoundError, match="No content found"):
            await gen.generate_from_topic("Gordon Wood")
        mock_llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_llm_returns_invalid_json(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"},
        ]
        mock_llm.generate.return_value = "This is not JSON at all"

        with pytest.raises(QuizGenerationError, match="invalid JSON") as exc_info:
            await gen.generate_from_topic("Test Topic")

        # Not a ValueError: routes must not turn an LLM failure into "topic not found"
        assert not isinstance(exc_info.value, ValueError)
        assert isinstance(exc_info.value.__cause__, json.JSONDecodeError)

    @pytest.mark.asyncio
    async def test_markdown_wrapped_json(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"},
        ]
        llm_response = '```json\n{"questions": [{"text": "Q?", "options": [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}, {"id": "c", "text": "C"}, {"id": "d", "text": "D"}], "correct_option_id": "a", "explanation": "Because.", "difficulty": "medium"}]}\n```'
        mock_llm.generate.return_value = llm_response

        quiz = await gen.generate_from_topic("Test")
        assert len(quiz.questions) == 1

    @pytest.mark.asyncio
    async def test_target_difficulty_easy(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Context for the test.", "id": "chunk_1"},
        ]
        llm_response = json.dumps(
            {
                "questions": [
                    {
                        "text": "Easy Q?",
                        "options": [
                            {"id": "a", "text": "A"},
                            {"id": "b", "text": "B"},
                            {"id": "c", "text": "C"},
                            {"id": "d", "text": "D"},
                        ],
                        "correct_option_id": "a",
                        "explanation": "Easy.",
                        "difficulty": "easy",
                        "difficulty_score": 0.15,
                    }
                ]
            }
        )
        mock_llm.generate.return_value = llm_response

        await gen.generate_from_topic("Test", target_difficulty="easy")
        # Verify prompt included easy difficulty guidance
        call_args = mock_llm.generate.call_args
        assert "easy" in call_args[1]["system_prompt"].lower() or "EASY" in call_args[1].get(
            "system_prompt", call_args[1].get("prompt", "")
        )

    @pytest.mark.asyncio
    async def test_multiple_questions_average_difficulty(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Context text for the test.", "id": "chunk_1"},
        ]
        llm_response = json.dumps(
            {
                "questions": [
                    {
                        "text": "Q1?",
                        "options": [
                            {"id": "a", "text": "A"},
                            {"id": "b", "text": "B"},
                            {"id": "c", "text": "C"},
                            {"id": "d", "text": "D"},
                        ],
                        "correct_option_id": "a",
                        "explanation": "E1.",
                        "difficulty": "easy",
                        "difficulty_score": 0.2,
                    },
                    {
                        "text": "Q2?",
                        "options": [
                            {"id": "a", "text": "A"},
                            {"id": "b", "text": "B"},
                            {"id": "c", "text": "C"},
                            {"id": "d", "text": "D"},
                        ],
                        "correct_option_id": "b",
                        "explanation": "E2.",
                        "difficulty": "hard",
                        "difficulty_score": 0.8,
                    },
                ]
            }
        )
        mock_llm.generate.return_value = llm_response

        quiz = await gen.generate_from_topic("Test", num_questions=2)
        assert quiz.average_difficulty == 0.5  # (0.2 + 0.8) / 2


def _question(**overrides):
    """A valid LLM question dict, with optional overrides (None removes a key)."""
    question = {
        "text": "Q?",
        "options": [
            {"id": "a", "text": "A"},
            {"id": "b", "text": "B"},
            {"id": "c", "text": "C"},
            {"id": "d", "text": "D"},
        ],
        "correct_option_id": "a",
        "explanation": "Because.",
        "difficulty": "medium",
    }
    for key, value in overrides.items():
        if value is None:
            question.pop(key)
        else:
            question[key] = value
    return question


@pytest.mark.unit
class TestInvalidLLMOutput:
    """Anything that is not valid quiz JSON raises QuizGenerationError."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "llm_response",
        [
            pytest.param("[1, 2, 3]", id="not-an-object"),
            pytest.param('{"items": []}', id="no-questions-key"),
            pytest.param('{"questions": "Q1, Q2"}', id="questions-not-a-list"),
            pytest.param('{"questions": []}', id="empty-questions"),
            pytest.param(json.dumps({"questions": ["What is X?"]}), id="question-not-an-object"),
            pytest.param(
                json.dumps({"questions": [_question(options=None)]}), id="missing-options"
            ),
            pytest.param(json.dumps({"questions": [_question(text=None)]}), id="missing-text"),
            pytest.param(
                json.dumps({"questions": [_question(options=["a", "b"])]}), id="options-not-objects"
            ),
            pytest.param(
                json.dumps({"questions": [_question(options=[{"id": "a"}])]}),
                id="option-missing-text",
            ),
            pytest.param(
                json.dumps({"questions": [_question(correct_option_id="z")]}),
                id="correct-option-not-offered",
            ),
            pytest.param(
                json.dumps({"questions": [_question(difficulty_score="very hard")]}),
                id="difficulty-score-not-a-number",
            ),
            pytest.param(json.dumps({"questions": [_question(text=42)]}), id="text-not-a-string"),
            pytest.param(
                json.dumps(
                    {
                        "questions": [
                            _question(
                                options=[
                                    {"id": "a", "text": "A"},
                                    {"id": "a", "text": "B"},
                                    {"id": "c", "text": "C"},
                                    {"id": "d", "text": "D"},
                                ]
                            )
                        ]
                    }
                ),
                id="duplicate-option-ids",
            ),
        ],
    )
    async def test_malformed_reply_raises_quiz_generation_error(self, llm_response):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"}
        ]
        mock_llm.generate.return_value = llm_response

        with pytest.raises(QuizGenerationError):
            await gen.generate_from_topic("Test Topic")

    @pytest.mark.asyncio
    async def test_error_names_the_malformed_question(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"}
        ]
        mock_llm.generate.return_value = json.dumps(
            {"questions": [_question(), _question(explanation=None)]}
        )

        with pytest.raises(QuizGenerationError, match="#2"):
            await gen.generate_from_topic("Test Topic")

    @pytest.mark.asyncio
    async def test_llm_errors_propagate_unchanged(self):
        from backend.app.core.exceptions import LLMConnectionError

        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"}
        ]
        mock_llm.generate.side_effect = LLMConnectionError("Ollama down")

        with pytest.raises(LLMConnectionError):
            await gen.generate_from_topic("Test Topic")

    @pytest.mark.asyncio
    async def test_difficulty_score_is_clamped(self):
        gen, mock_llm, mock_retriever = _make_generator()
        mock_retriever.retrieve.return_value = [
            {"text": "Some text on the test topic.", "id": "chunk_1"}
        ]
        mock_llm.generate.return_value = json.dumps(
            {"questions": [_question(difficulty_score=1.7), _question(difficulty_score=-0.4)]}
        )

        quiz = await gen.generate_from_topic("Test Topic", num_questions=2)

        assert [q.difficulty_score for q in quiz.questions] == [1.0, 0.0]
        assert [q.difficulty for q in quiz.questions] == ["hard", "easy"]
        assert quiz.average_difficulty == 0.5


@pytest.mark.unit
class TestGetQuizGenerator:
    """get_quiz_generator(None) uses default_subject and its prefixed index."""

    @pytest.fixture(autouse=True)
    def _clear_registry(self):
        from backend.app.student.quiz_generator import clear_quiz_generators

        clear_quiz_generators()
        yield
        clear_quiz_generators()

    def test_none_resolves_default_subject(self):
        from backend.app.core.subjects import get_default_subject_id
        from backend.app.student.quiz_generator import get_quiz_generator

        default_id = get_default_subject_id()
        with (
            patch("backend.app.student.quiz_generator.get_llm_client"),
            patch("backend.app.student.quiz_generator.get_retriever") as mock_get_retriever,
        ):
            generator = get_quiz_generator()
            assert generator.subject_id == default_id
            assert get_quiz_generator(default_id) is generator

        mock_get_retriever.assert_called_once_with(default_id)

    def test_generators_are_cached_per_subject(self):
        from backend.app.student.quiz_generator import get_quiz_generator

        with (
            patch("backend.app.student.quiz_generator.get_llm_client"),
            patch("backend.app.student.quiz_generator.get_retriever"),
        ):
            economics = get_quiz_generator("economics")
            history = get_quiz_generator("us_history")

        assert economics is not history
        assert economics.subject_id == "economics"

    def test_unknown_subject_raises_key_error(self):
        from backend.app.student.quiz_generator import get_quiz_generator

        with pytest.raises(KeyError):
            get_quiz_generator("no_such_subject")


# ---------------------------------------------------------------------------
# #347: the topic in the prompt, and a floor on the chunks a quiz is built from
# ---------------------------------------------------------------------------

# Chunks that hybrid retrieval returned for unrelated topics in the QA pass (#347).
HIROSHIMA = {
    "id": "chunk_hiroshima",
    "text": "On August 6, 1945, the B-29 Enola Gay dropped an atomic bomb on Hiroshima.",
    "section": "The Atomic Bomb",
    "module_title": "Victory in the Pacific",
}
RECONSTRUCTION = {
    "id": "chunk_reconstruction",
    "text": "Freedpeople told a congressional committee about the violence they faced.",
    "section": "Radical Reconstruction",
    "module_title": "The Collapse of Reconstruction",
}
AMERICAN_REVOLUTION = {
    "id": "chunk_revolution",
    "text": "The American Revolution began at Lexington and Concord in April 1775.",
    "section": "The Road to Independence",
    "module_title": "The Outbreak of the Revolution",
}
INDIFFERENCE_CURVES = {
    "id": "chunk_indifference",
    "text": "An indifference curve shows the combinations of two goods that give a consumer "
    "the same utility.",
    "section": "Indifference Curves",
    "module_title": "Indifference Curves",
}


def _reply(*questions) -> str:
    """An LLM reply holding the given questions (one valid question by default)."""
    return json.dumps({"questions": list(questions) or [_question()]})


def _floor_generator(chunks, rng=None):
    gen, mock_llm, mock_retriever = _make_generator(rng)
    mock_retriever.retrieve.return_value = chunks
    mock_llm.generate.return_value = _reply()
    return gen, mock_llm, mock_retriever


@pytest.mark.unit
class TestTopicTerms:
    """The words of a topic that a chunk must contain."""

    @pytest.mark.parametrize(
        ("topic", "terms"),
        [
            ("The Causes of the American Revolution", ["cause", "american", "revolution"]),
            ("Labor Markets", ["labor", "market"]),
            ("Lincoln’s Presidency", ["lincoln", "presidency"]),
            ("How tariffs affect trade", ["tariff", "affect", "trade"]),
            ("ＷＯＲＬＤ War II", ["world", "war", "ii"]),  # full-width letters, NFKC
            ("Supply and Demand and supply", ["supply", "demand"]),
            ("The", []),
            ("of and the", []),
        ],
    )
    def test_topic_terms(self, topic, terms):
        from backend.app.student.quiz_generator import topic_terms

        assert topic_terms(topic) == terms

    @pytest.mark.parametrize(
        ("topic", "words_in_chunk", "passes"),
        [
            # Up to three terms, 0.75 needs all of them
            ("Hundred Years War", "years of war", False),
            ("Hundred Years War", "the hundred years war", True),
            ("Laffer Curve", "a curve", False),
            # Four terms: one may be missing; five terms: one; eight terms: two
            ("Gross Domestic Product Growth", "gross domestic product", True),
            ("Gross Domestic Product Growth", "gross product", False),
            ("Causes of the Great Depression and the New Deal", "great depression new deal", True),
            ("one two three four five six seven eight", "one two three four five six", True),
            ("one two three four five six seven eight", "one two three four five", False),
        ],
    )
    def test_terms_needed_at_the_default_coverage(self, topic, words_in_chunk, passes):
        from backend.app.student.quiz_generator import is_about_topic, topic_terms

        chunk = {"text": words_in_chunk}
        coverage = 0.75
        assert is_about_topic(chunk, topic_terms(topic), coverage) is passes


@pytest.mark.unit
class TestRelevanceFloor:
    """Only chunks about the topic become quiz bases; none left is ContentNotFoundError (#347)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("topic", ["banana", "qwzx plorf vrmm", "The", "of and"])
    async def test_unrelated_chunks_raise_content_not_found(self, topic):
        gen, mock_llm, _ = _floor_generator([HIROSHIMA, RECONSTRUCTION])

        with pytest.raises(ContentNotFoundError, match="No content found"):
            await gen.generate_from_topic(topic)
        mock_llm.generate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_the_highest_ranked_chunk_on_the_topic_is_the_base(self):
        gen, mock_llm, _ = _floor_generator([HIROSHIMA, RECONSTRUCTION, AMERICAN_REVOLUTION])

        quiz = await gen.generate_from_topic("The American Revolution", num_questions=1)

        prompt = mock_llm.generate.await_args.kwargs["prompt"]
        assert AMERICAN_REVOLUTION["text"] in prompt
        assert HIROSHIMA["text"] not in prompt
        assert RECONSTRUCTION["text"] not in prompt
        assert quiz.questions[0].source_chunk_id == "chunk_revolution"

    @pytest.mark.asyncio
    async def test_candidates_are_retrieved_for_the_floor(self):
        from backend.app.student.quiz_generator import QUIZ_CANDIDATE_CHUNKS

        gen, _, mock_retriever = _floor_generator([AMERICAN_REVOLUTION])

        await gen.generate_from_topic("The American Revolution")

        mock_retriever.retrieve.assert_called_once_with(
            query="The American Revolution", top_k=QUIZ_CANDIDATE_CHUNKS
        )
        assert QUIZ_CANDIDATE_CHUNKS == 10

    @pytest.mark.asyncio
    async def test_a_shared_word_is_not_enough(self, monkeypatch):
        """The QA pass got indifference curves for "Laffer Curve"; one word of two is not enough."""
        from backend.app.core.settings import settings

        gen, mock_llm, _ = _floor_generator([INDIFFERENCE_CURVES])

        with pytest.raises(ContentNotFoundError):
            await gen.generate_from_topic("Laffer Curve")
        mock_llm.generate.assert_not_awaited()

        # Control: the coverage setting is what rejects it
        monkeypatch.setattr(settings, "quiz_topic_min_term_coverage", 0.5)
        quiz = await gen.generate_from_topic("Laffer Curve")
        assert quiz.questions[0].source_chunk_id == "chunk_indifference"

    @pytest.mark.asyncio
    async def test_full_coverage_needs_every_word(self, monkeypatch):
        from backend.app.core.settings import settings

        chunk = {"id": "chunk_1", "text": "The Great Depression ended with the New Deal."}
        topic = "Causes of the Great Depression and the New Deal"
        gen, _, _ = _floor_generator([chunk])

        quiz = await gen.generate_from_topic(topic)
        assert quiz.questions[0].source_chunk_id == "chunk_1"

        monkeypatch.setattr(settings, "quiz_topic_min_term_coverage", 1.0)
        with pytest.raises(ContentNotFoundError):
            await gen.generate_from_topic(topic)

    @pytest.mark.asyncio
    async def test_plurals_and_case_are_folded(self):
        chunk = {"id": "chunk_1", "text": "In the LABOR MARKET, wages are the price of labor."}
        gen, _, _ = _floor_generator([chunk])

        quiz = await gen.generate_from_topic("Labor Markets")

        assert quiz.questions[0].source_chunk_id == "chunk_1"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("field", ["section", "module_title"])
    async def test_a_word_in_the_headings_counts(self, field):
        chunk = {"id": "chunk_1", "text": "Prices rose by 10% that year.", field: "Inflation"}
        gen, _, _ = _floor_generator([chunk])

        quiz = await gen.generate_from_topic("Inflation")

        assert quiz.questions[0].source_chunk_id == "chunk_1"

    @pytest.mark.asyncio
    async def test_key_terms_do_not_count(self):
        """Key terms are listed for the whole module, so they do not make a chunk on-topic."""
        chunk = {"id": "chunk_1", "text": "Prices rose by 10% that year.", "key_terms": ["banana"]}
        gen, _, _ = _floor_generator([chunk])

        with pytest.raises(ContentNotFoundError):
            await gen.generate_from_topic("banana")


@pytest.mark.unit
class TestTopicInPrompt:
    """The prompt names the topic and asks for questions about it (#347)."""

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_user_prompt_names_the_topic(self, target):
        gen, _, _ = _make_generator()

        prompt = gen._build_user_prompt(
            3, "Passage text.", target_difficulty=target, topic="The American Revolution"
        )

        assert "TOPIC: The American Revolution" in prompt
        assert "Every question must be about The American Revolution." in prompt
        assert "Passage text." in prompt

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_system_prompt_asks_for_the_requested_topic(self, target):
        gen, _, _ = _make_generator()

        prompt = gen._build_system_prompt(target)

        assert "questions about the requested topic" in prompt
        assert "Leave out anything in the source passage that is not about the topic." in prompt

    @pytest.mark.asyncio
    async def test_the_llm_gets_the_topic(self):
        gen, mock_llm, _ = _floor_generator([AMERICAN_REVOLUTION])

        await gen.generate_from_topic("The American Revolution", target_difficulty="hard")

        assert "TOPIC: The American Revolution" in mock_llm.generate.await_args.kwargs["prompt"]


@pytest.mark.unit
class TestNoReferencesToTheText:
    """The prompt forbids references to the unseen passage and to option letters (#349)."""

    FORBIDDEN_PHRASES = (
        '"the text"',
        '"the passage"',
        '"the excerpt"',
        '"the author"',
        '"the chapter"',
        '"according to the text"',
        '"according to the context"',
    )

    @staticmethod
    def _rule(prompt: str, start: str) -> str:
        """The prompt line that starts with ``start``."""
        lines = [line for line in prompt.splitlines() if line.startswith(start)]
        assert len(lines) == 1, start
        return lines[0]

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_system_prompt_pins_the_rule(self, target):
        gen, _, _ = _make_generator()

        prompt = gen._build_system_prompt(target)

        assert "The student never sees the source passage" in prompt
        never_write = self._rule(prompt, "- Never write ")
        for phrase in self.FORBIDDEN_PHRASES:
            assert phrase in never_write, phrase
        letters = self._rule(prompt, "- Never refer to an option by a letter or a position")
        assert "restate the answer itself" in letters
        assert "the person described" in self._rule(prompt, "- Name the people, events")

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_prompts_do_not_invite_references_to_the_text(self, target):
        gen, _, _ = _make_generator()

        system_prompt = gen._build_system_prompt(target)
        user_prompt = gen._build_user_prompt(3, "Passage.", target, topic="Inflation")

        for invitation in (
            "based ONLY on the provided text",
            "based on the text",
            "based on this text",
            "why B is correct",
            '"correct_option_id": "b"',
            "Option A",
        ):
            assert invitation not in system_prompt, invitation
            assert invitation not in user_prompt, invitation
        assert "SOURCE PASSAGE (for you only; the student never sees it):" in user_prompt
        assert "make sense without the source passage" in user_prompt

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_the_prompts_say_the_text_only_to_forbid_it(self, target):
        """The band lines and the rest of the prompts call it "the source passage"."""
        gen, _, _ = _make_generator()

        system_prompt = gen._build_system_prompt(target)
        user_prompt = gen._build_user_prompt(3, "Passage.", target, topic="Inflation")

        def citing(prompt: str) -> list[str]:
            return [
                line
                for line in prompt.splitlines()
                if "the text" in line.casefold() or "the passage" in line.casefold()
            ]

        assert citing(system_prompt) == [self._rule(system_prompt, "- Never write ")]
        assert citing(user_prompt) == []

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_system_prompt_forbids_options_that_depend_on_their_position(self, target):
        """The shuffle (#348) would move "All of the above" to the top, so it is forbidden."""
        gen, _, _ = _make_generator()

        rule = self._rule(gen._build_system_prompt(target), "- Every option must stand on its own")

        assert "shown in random order" in rule
        for phrase in ('"All of the above"', '"None of the above"', '"Both A and C"'):
            assert phrase in rule, phrase


# ---------------------------------------------------------------------------
# #348: the options are shuffled and the key moves with the correct text
# ---------------------------------------------------------------------------

CORRECT_TEXT = "The correct answer"


def _keyed_question(key: str = "b", number: int = 1):
    """A question whose LLM key is ``key``; option texts name their original id."""
    options = [
        {"id": option_id, "text": CORRECT_TEXT if option_id == key else f"Distractor {option_id}"}
        for option_id in "abcd"
    ]
    return _question(text=f"Question {number}?", options=options, correct_option_id=key)


async def _keyed_quiz(rng: random.Random, num_questions: int, key: str = "b"):
    gen, mock_llm, _ = _floor_generator([AMERICAN_REVOLUTION], rng=rng)
    mock_llm.generate.return_value = _reply(
        *(_keyed_question(key, n) for n in range(1, num_questions + 1))
    )
    return await gen.generate_from_topic("The American Revolution", num_questions=num_questions)


@pytest.mark.unit
class TestShuffle:
    """Options are shuffled server-side; the correct text keeps its key (#348)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["a", "b", "c", "d"])
    async def test_the_key_moves_with_the_correct_text(self, key):
        quiz = await _keyed_quiz(random.Random(7), num_questions=20, key=key)

        for question in quiz.questions:
            texts = {option.id: option.text for option in question.options}
            assert texts[question.correct_option_id] == CORRECT_TEXT
            assert [option.id for option in question.options] == ["a", "b", "c", "d"]
            assert sorted(texts.values()) == sorted(
                [CORRECT_TEXT] + [f"Distractor {i}" for i in "abcd" if i != key]
            )
        # The options did move: the key is not on the LLM's letter every time
        assert {question.correct_option_id for question in quiz.questions} != {key}

    def test_the_default_generator_is_not_predictable(self):
        """Without an injected generator, the shuffle uses the operating system's source.

        A seeded Mersenne Twister would let earlier quizzes predict where later answers sit.
        """
        gen, _, _ = _make_generator(None)
        assert isinstance(gen._rng, random.SystemRandom)

    @pytest.mark.asyncio
    async def test_the_order_follows_the_seed(self):
        first = await _keyed_quiz(random.Random(42), num_questions=10)
        second = await _keyed_quiz(random.Random(42), num_questions=10)
        other_seed = await _keyed_quiz(random.Random(43), num_questions=10)

        def layout(quiz):
            return [
                ([option.text for option in q.options], q.correct_option_id) for q in quiz.questions
            ]

        assert layout(first) == layout(second)
        assert layout(first) != layout(other_seed)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("seed", [0, 1, 2])
    async def test_each_position_is_correct_about_a_quarter_of_the_time(self, seed):
        """#348's criterion: over at least 100 questions, each position is correct 20-30%.

        The LLM puts the key on "b" every time, as the old prompt example did; 100 quizzes
        of 10 questions give 1000 questions.
        """
        rng = random.Random(seed)
        keys: Counter[str] = Counter()
        for _ in range(100):
            quiz = await _keyed_quiz(rng, num_questions=10, key="b")
            keys.update(question.correct_option_id for question in quiz.questions)

        total = sum(keys.values())
        assert total == 1000
        for position in "abcd":
            assert 0.20 <= keys[position] / total <= 0.30, (position, keys)


# ---------------------------------------------------------------------------
# #399: every delivered question has the options a, b, c and d
# ---------------------------------------------------------------------------


def _options(*ids: str) -> list[dict[str, str]]:
    return [{"id": option_id, "text": f"Answer {option_id}"} for option_id in ids]


@pytest.mark.unit
class TestOptionIds:
    """The learner model's guess (one over the option count) holds for delivered questions.

    Before #399 a reply with three or five options, or other ids, was delivered as it came,
    so a blind guess could be right one time in three or five.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "options",
        [
            pytest.param(_options("a", "b", "c"), id="three-options"),
            pytest.param(_options("a", "b", "c", "d", "e"), id="five-options"),
            pytest.param(_options("a", "b", "c", "e"), id="ids-a-b-c-e"),
            pytest.param(_options("1", "2", "3", "4"), id="numbered-ids"),
            # "A" is read as "a", so this reply offers "a" twice and no "d"
            pytest.param(_options("a", "A", "b", "c"), id="same-id-in-two-cases"),
        ],
    )
    async def test_other_options_are_an_invalid_reply(self, options):
        gen, mock_llm, _ = _floor_generator([AMERICAN_REVOLUTION])
        mock_llm.generate.return_value = _reply(
            _question(), _question(options=options, correct_option_id=options[0]["id"])
        )

        with pytest.raises(QuizGenerationError, match=r"#2: .*option ids"):
            await gen.generate_from_topic("The American Revolution", num_questions=2)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("ids", "key"),
        [
            pytest.param(("A", "B", "C", "D"), "C", id="upper-case-ids"),
            pytest.param((" a", "b ", "C", "d"), " c ", id="spaces-and-mixed-case"),
        ],
    )
    async def test_ids_are_read_in_lower_case_without_spaces(self, ids, key):
        """A reply with "A" to "D" still has the options a to d, and is delivered with them.

        Rejecting it would fail the whole quiz (502) over a small model's capitals. Before
        #399 such ids were delivered as they came, and a key with spaces matched no option.
        """
        gen, mock_llm, _ = _floor_generator([AMERICAN_REVOLUTION], rng=random.Random(5))
        mock_llm.generate.return_value = _reply(
            _question(options=_options(*ids), correct_option_id=key)
        )

        quiz = await gen.generate_from_topic("The American Revolution", num_questions=1)

        (question,) = quiz.questions
        assert [option.id for option in question.options] == ["a", "b", "c", "d"]
        texts = {option.id: option.text for option in question.options}
        assert texts[question.correct_option_id] == "Answer C"

    @pytest.mark.asyncio
    async def test_the_options_may_come_in_any_order(self):
        """Only the set of ids is checked; the key still moves with the correct text."""
        gen, mock_llm, _ = _floor_generator([AMERICAN_REVOLUTION], rng=random.Random(5))
        options = _options("d", "c", "b", "a")
        mock_llm.generate.return_value = _reply(_question(options=options, correct_option_id="c"))

        quiz = await gen.generate_from_topic("The American Revolution", num_questions=1)

        (question,) = quiz.questions
        texts = {option.id: option.text for option in question.options}
        assert sorted(texts) == ["a", "b", "c", "d"]
        assert texts[question.correct_option_id] == "Answer c"

    @pytest.mark.parametrize("target", [None, "easy", "medium", "hard"])
    def test_the_prompt_asks_for_the_option_ids(self, target):
        """The rule and the JSON example come from QUIZ_OPTION_IDS."""
        gen, _, _ = _make_generator()

        prompt = gen._build_system_prompt(target)

        assert 'Give every question exactly 4 options, with the ids "a", "b", "c" and "d".' in (
            prompt.splitlines()
        )
        example = [line.strip() for line in prompt.splitlines() if line.strip().startswith('{"id"')]
        assert example == [
            '{"id": "a", "text": "An answer"},',
            '{"id": "b", "text": "An answer"},',
            '{"id": "c", "text": "An answer"},',
            '{"id": "d", "text": "An answer"}',
        ]
