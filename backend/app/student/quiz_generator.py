"""
Quiz generation from textbook content.

Retrieves candidate chunks for a topic from the subject's index, keeps those that are
about the topic (they contain enough of its words, see ``is_about_topic``), and asks the
LLM for multiple-choice questions on the topic from the highest-ranked one, returned as
JSON. The options of each question are shuffled before the quiz is returned.
"""

import json
import math
import random
import re
import unicodedata
import uuid
from collections.abc import Sequence
from typing import Any, Literal

from loguru import logger

from backend.app.core.exceptions import ContentNotFoundError, QuizGenerationError
from backend.app.core.settings import settings
from backend.app.core.subjects import get_subject
from backend.app.kg.normalize import singularize
from backend.app.nlp.llm_client import get_llm_client
from backend.app.rag.retriever import get_retriever, is_reference_section
from backend.app.ui_payloads.quiz import QUIZ_OPTION_IDS, Quiz, QuizOption, QuizQuestion

# Chunks retrieved per quiz before the topic floor. Hybrid retrieval returns ``top_k`` of the
# fused BM25 and kNN lists, so 5 would keep only about the BM25 top 2 or 3; 10 keeps about
# the top 5 and lets the floor find a chunk on the topic when the first hits are not.
QUIZ_CANDIDATE_CHUNKS = 10

# Words of a topic that say nothing about its subject matter: articles, conjunctions,
# prepositions, question words and auxiliaries ("How tariffs affect trade"), and the "s" of
# a possessive ("Lincoln's").
_TOPIC_STOPWORDS = frozenset(
    {"a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "from", "by"}
    | {"with", "into", "as", "vs", "versus", "about", "s"}
    | {"how", "what", "why", "when", "where", "which", "who"}
    | {"is", "are", "was", "were", "do", "does", "did"}
)
_WORD_RE = re.compile(r"[^\W_]+")

# The options the prompt asks for (QUIZ_OPTION_IDS): a rule and the lines of the JSON example
_OPTION_RULE = (
    f"Give every question exactly {len(QUIZ_OPTION_IDS)} options, with the ids "
    + ", ".join(f'"{option_id}"' for option_id in QUIZ_OPTION_IDS[:-1])
    + f' and "{QUIZ_OPTION_IDS[-1]}".'
)
_OPTIONS_EXAMPLE = ",\n".join(
    f'        {{"id": "{option_id}", "text": "An answer"}}' for option_id in QUIZ_OPTION_IDS
)


def _option_id(raw: str) -> str:
    """An option id as the generator compares and delivers it: stripped and in lower case."""
    return raw.strip().lower()


def _raw_words(text: str) -> list[str]:
    """Letter and digit runs of the text, after NFKC normalisation and case folding."""
    return _WORD_RE.findall(unicodedata.normalize("NFKC", text).casefold())


def topic_terms(topic: str) -> list[str]:
    """
    The content words of a quiz topic, singularised, without duplicates, in order.

    "The Causes of the American Revolution" gives ["cause", "american", "revolution"].
    A topic of stop words only ("The", "of and") gives no terms.
    """
    terms: list[str] = []
    for word in _raw_words(topic):
        if word in _TOPIC_STOPWORDS:
            continue
        term = singularize(word)
        if term not in terms:
            terms.append(term)
    return terms


def is_about_topic(chunk: dict, terms: Sequence[str], coverage: float) -> bool:
    """
    True when the chunk contains at least ``coverage`` of the topic's terms, rounded up.

    The words are taken from the chunk's text, section and module title, singularised like
    the terms, so "Labor Markets" matches "the labor market". Key terms are not used: they
    are listed for the whole module, not for the chunk. No terms means no match.

    Hybrid retrieval scores are reciprocal-rank sums, which depend on ranks only, so an
    unrelated topic ("banana") gets the same top score as a real one; this check is the
    floor that the scores cannot provide.
    """
    if not terms:
        return False
    words: set[str] = set()
    for field in ("text", "section", "module_title"):
        value = chunk.get(field)
        if isinstance(value, str):
            words.update(singularize(word) for word in _raw_words(value))
    # round() first, so 0.75 * 4 counts as 3 and not as 3.0000000000000004
    required = max(1, math.ceil(round(coverage * len(terms), 9)))
    return sum(term in words for term in terms) >= required


class QuizGenerator:
    """Generates adaptive quizzes from knowledge graph content."""

    def __init__(self, subject_id: str | None = None, rng: random.Random | None = None):
        """
        Initialize quiz generator.

        Args:
            subject_id: Subject identifier for multi-subject support.
                       If None, uses default_subject from config/subjects.yaml.
            rng: Random generator that shuffles the answer options; tests pass a seeded
                one. Defaults to ``random.SystemRandom()``, so the positions of the correct
                answers cannot be predicted from earlier quizzes.
        """
        self.subject_id = get_subject(subject_id).id
        self.llm = get_llm_client()
        self.retriever = get_retriever(self.subject_id)
        self._rng = rng or random.SystemRandom()

    async def generate_from_topic(
        self,
        topic: str,
        num_questions: int = 3,
        target_difficulty: Literal["easy", "medium", "hard"] | None = None,
    ) -> Quiz:
        """
        Generate a quiz based on a topic string.

        Args:
            topic: The topic to generate questions about
            num_questions: Number of questions to generate
            target_difficulty: Optional specific difficulty level to target.
                               If None, generates mixed difficulty questions.

        Returns:
            Quiz object with generated questions

        Raises:
            ContentNotFoundError: If no retrieved chunk is about the topic
            QuizGenerationError: If the LLM reply is not valid quiz JSON
        """
        logger.info(
            f"Generating quiz for topic: {topic} (target_difficulty={target_difficulty or 'mixed'})"
        )

        # 1. Retrieve candidates. A bibliography chunk matches a topic through its book
        # titles, so skip reference sections.
        candidates = [
            chunk
            for chunk in self.retriever.retrieve(query=topic, top_k=QUIZ_CANDIDATE_CHUNKS)
            if not is_reference_section(chunk)
        ]

        # 2. Relevance floor: retrieval always returns hits, so keep only the chunks that
        # contain the topic's words (#347). None left is the documented 404.
        terms = topic_terms(topic)
        coverage = settings.quiz_topic_min_term_coverage
        chunks = [chunk for chunk in candidates if is_about_topic(chunk, terms, coverage)]
        if not chunks:
            logger.warning(
                f"No content found for topic: {topic} ({len(candidates)} candidates, none "
                f"contains enough of the terms {terms})"
            )
            raise ContentNotFoundError(f"No content found for {topic}")
        if len(chunks) < len(candidates):
            logger.info(
                f"Topic floor dropped {len(candidates) - len(chunks)} of {len(candidates)} "
                f"candidates for topic: {topic}"
            )

        # 3. The highest-ranked chunk on the topic is the quiz base
        base_chunk = chunks[0]
        context_text = base_chunk["text"]
        chunk_id = base_chunk.get("id")

        # 4. Build the prompts: the topic, and the difficulty band if one is targeted
        system_prompt = self._build_system_prompt(target_difficulty)
        user_prompt = self._build_user_prompt(
            num_questions, context_text, target_difficulty, topic=topic
        )

        response_text = await self.llm.generate(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.3,  # low temp for structured output
            max_tokens=2048,
        )

        try:
            questions = self._parse_questions(response_text, chunk_id=chunk_id, topic=topic)
        except QuizGenerationError as e:
            logger.error(f"Quiz generation failed for topic {topic!r}: {e}")
            raise

        # Calculate average difficulty
        avg_difficulty = sum(q.difficulty_score or 0.0 for q in questions) / len(questions)

        return Quiz(
            id=str(uuid.uuid4()),
            title=f"Assessment: {topic}",
            questions=questions,
            average_difficulty=round(avg_difficulty, 2),
        )

    def _parse_questions(
        self, response_text: str, chunk_id: str | None, topic: str
    ) -> list[QuizQuestion]:
        """Parse the LLM reply into questions; raise QuizGenerationError if it is invalid."""
        # Clean up potential markdown formatting (```json ... ```)
        try:
            data = json.loads(self._clean_json_response(response_text))
        except json.JSONDecodeError as e:
            raise QuizGenerationError(f"LLM returned invalid JSON: {e}") from e

        raw_questions = data.get("questions") if isinstance(data, dict) else None
        if not isinstance(raw_questions, list) or not raw_questions:
            raise QuizGenerationError("LLM reply does not contain a non-empty 'questions' list")

        questions = []
        for number, q_data in enumerate(raw_questions, start=1):
            try:
                questions.append(self._build_question(q_data, chunk_id, topic))
            except (KeyError, TypeError, ValueError) as e:  # pydantic errors are ValueErrors
                raise QuizGenerationError(
                    f"LLM returned a malformed question #{number}: {e!r}"
                ) from e
        return questions

    def _build_question(self, q_data: Any, chunk_id: str | None, topic: str) -> QuizQuestion:
        """Build one question from the LLM's dict; raises KeyError/TypeError/ValueError."""
        if not isinstance(q_data, dict):
            raise TypeError(f"expected a JSON object, got {type(q_data).__name__}")

        # Use LLM-provided score if available, otherwise fall back to parsing the label
        llm_score = q_data.get("difficulty_score")
        if llm_score is not None:
            difficulty_score = min(max(float(llm_score), 0.0), 1.0)
            difficulty = self._score_to_difficulty(difficulty_score)
        else:
            difficulty, difficulty_score = self._parse_difficulty(
                str(q_data.get("difficulty", "medium"))
            )

        # Ids are read in lower case without surrounding spaces, so "A" to "D" are "a" to "d"
        options = [
            QuizOption(id=_option_id(option.id), text=option.text)
            for option in (QuizOption(**opt) for opt in q_data["options"])
        ]
        option_ids = [option.id for option in options]
        if len(set(option_ids)) != len(option_ids):
            raise ValueError(f"duplicate option ids {option_ids!r}")
        # Every delivered question has these options, so a blind guess is right one time in
        # len(QUIZ_OPTION_IDS): the learner model's guess parameter (BKT_PARAMETERS) is that.
        if set(option_ids) != set(QUIZ_OPTION_IDS):
            raise ValueError(f"option ids {option_ids!r} are not exactly {list(QUIZ_OPTION_IDS)!r}")
        correct_option_id = q_data["correct_option_id"]
        if isinstance(correct_option_id, str):
            correct_option_id = _option_id(correct_option_id)
        if correct_option_id not in option_ids:
            raise ValueError(f"correct_option_id {correct_option_id!r} matches no option")

        options, correct_option_id = self._shuffle_options(options, correct_option_id)

        return QuizQuestion(
            id=str(uuid.uuid4()),
            text=q_data["text"],
            options=options,
            correct_option_id=correct_option_id,
            explanation=q_data["explanation"],
            source_chunk_id=chunk_id,
            related_concept=topic,
            difficulty=difficulty,
            difficulty_score=difficulty_score,
        )

    def _shuffle_options(
        self, options: list[QuizOption], correct_option_id: str
    ) -> tuple[list[QuizOption], str]:
        """
        Shuffle the option texts; the correct answer's id moves with its text (#348).

        LLMs put the correct answer in the first positions far more often than in the last,
        so the order they return is a give-away. The ids keep their order ("a", "b", "c",
        "d" from the top), and each option text, the correct one included, gets the id of
        the position it lands in.
        """
        ids = [option.id for option in options]
        order = list(range(len(options)))
        self._rng.shuffle(order)
        shuffled = [
            QuizOption(id=ids[position], text=options[source].text)
            for position, source in enumerate(order)
        ]
        return shuffled, ids[order.index(ids.index(correct_option_id))]

    def _build_system_prompt(
        self,
        target_difficulty: Literal["easy", "medium", "hard"] | None = None,
    ) -> str:
        """Build system prompt based on difficulty targeting."""
        base_prompt = f"""You are an experienced educator who writes quiz questions that help students learn.
Create multiple-choice questions about the requested topic, using only facts from the source passage.
Leave out anything in the source passage that is not about the topic.

The student never sees the source passage, and the options are shown without letters.
Every question and every explanation must make sense on its own:
- Never write "the text", "the passage", "the excerpt", "the author", "the chapter", "according to the text", "according to the context" or anything similar.
- Never refer to an option by a letter or a position ("A", "option B", "the first answer"); restate the answer itself.
- Name the people, events, places and dates, instead of "the person described" or "this event".
- Make every distractor plausible and about as long as the correct answer.
- Every option must stand on its own, because the options are shown in random order: no "All of the above", "None of the above", "Both A and C" or other options that point to other options.

For each question, estimate its difficulty:
- "difficulty": one of "easy", "medium", or "hard"
- "difficulty_score": a precise number from 0.0 to 1.0 where:
  - 0.0-0.3: Easy (direct recall, single fact)
  - 0.3-0.6: Medium (requires understanding, some inference)
  - 0.6-1.0: Hard (synthesis, analysis, application of multiple concepts)

{_OPTION_RULE}
Return the output as a valid JSON object with the following structure:
{{
  "questions": [
    {{
      "text": "Question text here?",
      "options": [
{_OPTIONS_EXAMPLE}
      ],
      "correct_option_id": "<id of the correct option>",
      "explanation": "Why the correct answer is right, in one or two sentences that name the facts.",
      "difficulty": "medium",
      "difficulty_score": 0.45
    }}
  ]
}}
"""
        if target_difficulty:
            difficulty_guidance = {
                "easy": """
IMPORTANT: Generate ONLY EASY questions with difficulty_score between 0.1 and 0.3. Easy questions should:
- Test direct recall of facts stated in the source passage
- Have one clearly correct answer that is explicitly stated
- Avoid requiring inference or connecting multiple concepts
- Use simple, straightforward language""",
                "medium": """
IMPORTANT: Generate ONLY MEDIUM difficulty questions with difficulty_score between 0.35 and 0.6. Medium questions should:
- Require understanding and application of concepts
- May need connecting two related facts from the source passage
- Test comprehension, not just memorization
- Have plausible distractors but a clear correct answer""",
                "hard": """
IMPORTANT: Generate ONLY HARD questions with difficulty_score between 0.65 and 0.9. Hard questions should:
- Require synthesis or analysis of multiple concepts
- Test application to new scenarios or deeper understanding
- May require making inferences beyond what's explicitly stated
- Have sophisticated distractors that require careful analysis""",
            }
            return base_prompt + difficulty_guidance.get(target_difficulty, "")

        return base_prompt

    def _build_user_prompt(
        self,
        num_questions: int,
        context_text: str,
        target_difficulty: Literal["easy", "medium", "hard"] | None = None,
        *,
        topic: str,
    ) -> str:
        """Build user prompt: the topic, the source passage and the difficulty targeting."""
        source = f"""TOPIC: {topic}

SOURCE PASSAGE (for you only; the student never sees it):
{context_text}"""
        stand_alone = (
            f"Every question must be about {topic}. Write questions and explanations that make "
            "sense without the source passage."
        )
        if target_difficulty:
            return f"""Create {num_questions} multiple-choice questions at the {target_difficulty.upper()} difficulty level.

{source}

REMEMBER: ALL questions must be {target_difficulty.upper()} difficulty.
Ensure questions test understanding appropriate for {target_difficulty} level.
{stand_alone}
JSON Output:"""
        else:
            return f"""Create {num_questions} multiple-choice questions of varying difficulty.

{source}

Include a mix of easy, medium, and hard questions.
Ensure questions test understanding, not just recall.
{stand_alone}
JSON Output:"""

    def _score_to_difficulty(self, score: float) -> Literal["easy", "medium", "hard"]:
        """Convert numeric score to difficulty label."""
        if score < 0.35:
            return "easy"
        elif score < 0.65:
            return "medium"
        else:
            return "hard"

    def _parse_difficulty(
        self, difficulty_str: str
    ) -> tuple[Literal["easy", "medium", "hard"], float]:
        """
        Parse difficulty string and return normalized level and score.
        Fallback when LLM doesn't provide numeric score.

        Args:
            difficulty_str: Difficulty level from LLM (easy/medium/hard)

        Returns:
            Tuple of (difficulty level, heuristic difficulty score 0.0-1.0)
        """
        difficulty_str = difficulty_str.lower().strip()

        if difficulty_str == "easy":
            return "easy", 0.25
        elif difficulty_str == "hard":
            return "hard", 0.75
        else:
            return "medium", 0.5

    def _clean_json_response(self, text: str) -> str:
        """Extract JSON from potential markdown blocks."""
        if "```json" in text:
            pattern = r"```json(.*?)```"
            match = re.search(pattern, text, re.DOTALL)
            if match:
                return match.group(1).strip()
        if "```" in text:
            pattern = r"```(.*?)```"
            match = re.search(pattern, text, re.DOTALL)
            if match:
                return match.group(1).strip()
        return text.strip()


# Registry of quiz generators per subject
_quiz_generators: dict[str, QuizGenerator] = {}


def get_quiz_generator(subject_id: str | None = None) -> QuizGenerator:
    """
    Get or create a quiz generator instance for a specific subject.

    Args:
        subject_id: Subject identifier (e.g., "us_history", "biology").
                   If None, uses default_subject from config/subjects.yaml.

    Returns:
        QuizGenerator instance configured for the subject
    """
    resolved_id = get_subject(subject_id).id

    # Return cached generator if available
    if resolved_id in _quiz_generators:
        return _quiz_generators[resolved_id]

    # Create new generator with subject-specific configuration
    generator = QuizGenerator(subject_id=resolved_id)

    # Cache the generator
    _quiz_generators[resolved_id] = generator

    return generator


def clear_quiz_generators() -> None:
    """Clear all cached quiz generators."""
    _quiz_generators.clear()
    logger.info("Cleared all cached quiz generators")
