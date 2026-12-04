"""
What the scripted demo answers say: the content rules of `make demo-client-check` (#361).

The gate used to check only the shape of the answers (at least 40 characters, a source,
an expanded concept; a quiz question with options), so it passed a refusal and a quiz question
about "the text". This script asks the questions in docs/demo/scripted_questions.yaml against
the running API and applies the rules listed there:

- **Chat questions:** the shape checks; no refusal (a refusal or hedge phrase from the file,
  or a sentence that `scripts/evaluate_rag.py`'s refusal heuristic flags; naming the context,
  as in "Based on the provided context, ...", is not a refusal); the expected terms;
  a source from an expected section, when the file names one; fewer than half of the sources
  from "Further Reading" or a review block.
- **Chat starters:** no refusal (#340). A starter that is also a chat question is asked once,
  under the chat question's rules.
- **Quiz topics:** the shape checks; each question names the topic or an accepted term in its
  text or an option; no question, option or explanation refers to a text the student never
  sees (#349).

Chat requests use top_k 5, as the chat page and the committed evaluation runs do. A request
that gets HTTP 429 waits as the response asks (at most 65 seconds) and is retried up to twice:
`make demo-eval` paces itself to the same /ask limit and may have used part of the window.

Each failure names the question (or the quiz topic) and the rule it broke. The exit status is
1 when a rule fails and 2 when the questions file cannot be read.

    poetry run python scripts/demo_content_check.py [--api-url URL] [--questions FILE]
"""

import argparse
import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.core.eval_attribution import source_matches  # noqa: E402
from backend.app.rag.retriever import is_reference_section  # noqa: E402
from scripts.evaluate_rag import (  # noqa: E402
    _SENTENCE_BREAK_RE,
    _looks_like_refusal,
    _retry_after_seconds,
)

QUESTIONS_FILE = PROJECT_ROOT / "docs" / "demo" / "scripted_questions.yaml"

# The chat page and every committed evaluation run ask with top_k 5. With hybrid retrieval
# top_k also caps each channel before fusion, so a top_k 3 request does not return the first
# three sources of a top_k 5 one. The recorded answers the rules were checked on are top_k 5.
CHAT_TOP_K = 5
QUIZ_NUM_QUESTIONS = 1
DEFAULT_TIMEOUT_SECONDS = 120.0
# HTTP 429: wait for Retry-After, capped, and retry. The API's default /ask limit is 10 per
# minute, and `make demo-eval` may have used part of the current window.
MAX_RATE_LIMIT_RETRIES = 2
MAX_RETRY_WAIT_SECONDS = 65.0
MIN_ANSWER_CHARS = 40
ASK_PATH = "/api/v1/ask"
QUIZ_PATH = "/api/v1/quiz/generate"

# Rule names, as the failures print them
RULE_REQUEST = "request"
RULE_SHAPE = "shape"
RULE_REFUSAL = "refusal"
RULE_EXPECTED_TERMS = "expected terms"
RULE_EXPECTED_SECTIONS = "expected sections"
RULE_REFERENCE_SOURCES = "reference sources"
RULE_TOPIC = "topic"
RULE_UNSEEN_TEXT = "unseen text"

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_SNIPPET_CHARS = 60
_SENTENCE_CHARS = 200


@dataclass(frozen=True)
class ChatQuestion:
    """A scripted chat question and the terms and sections its answer needs."""

    question: str
    all_of: tuple[str, ...] = ()
    any_of: tuple[str, ...] = ()
    expected_sections: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuizTopic:
    """A scripted quiz topic and the terms that count as naming it."""

    topic: str
    accepted_terms: tuple[str, ...]


@dataclass(frozen=True)
class DemoScript:
    """The contents of docs/demo/scripted_questions.yaml."""

    subject: str
    chat: tuple[ChatQuestion, ...]
    chat_starters: tuple[str, ...]
    quiz: tuple[QuizTopic, ...]
    refusal_phrases: tuple[str, ...]
    unseen_text_phrases: tuple[str, ...]
    review_headings: tuple[str, ...]

    def chat_question(self, question: str) -> ChatQuestion:
        """The scripted chat question with this text."""
        return next(entry for entry in self.chat if entry.question == question)

    def quiz_topic(self, topic: str) -> QuizTopic:
        """The scripted quiz topic with this name."""
        return next(entry for entry in self.quiz if entry.topic == topic)


@dataclass(frozen=True)
class Failure:
    """A rule that a response broke. ``item`` names what was asked."""

    item: str
    rule: str
    detail: str

    def __str__(self) -> str:
        return f'{self.item} broke the "{self.rule}" rule: {self.detail}'


def chat_item(question: str) -> str:
    return f'chat question "{question}"'


def starter_item(question: str) -> str:
    return f'chat starter "{question}"'


def quiz_item(topic: str) -> str:
    return f'quiz topic "{topic}"'


# ---------------------------------------------------------------------------
# Loading the questions file
# ---------------------------------------------------------------------------

_CHAT_KEYS = {"question", "expected_terms", "expected_sections"}
_TERM_KEYS = {"all_of", "any_of"}
_QUIZ_KEYS = {"topic", "accepted_terms"}


def _strings(value: Any, where: str, *, required: bool = True) -> tuple[str, ...]:
    if value is None and not required:
        return ()
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise ValueError(f"{where} must be a list of non-empty strings")
    if required and not value:
        raise ValueError(f"{where} must not be empty")
    return tuple(value)


def _mapping(value: Any, where: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping")
    unknown = sorted(set(value) - keys)
    if unknown:
        raise ValueError(f"{where} has unknown keys: {', '.join(unknown)}")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where} must be a non-empty string")
    return value


def _chat_question(entry: Any, index: int) -> ChatQuestion:
    where = f"chat[{index}]"
    entry = _mapping(entry, where, _CHAT_KEYS)
    question = _text(entry.get("question"), f"{where}.question")
    terms = _mapping(entry.get("expected_terms"), f"{where}.expected_terms", _TERM_KEYS)
    all_of = _strings(terms.get("all_of"), f"{where}.expected_terms.all_of", required=False)
    any_of = _strings(terms.get("any_of"), f"{where}.expected_terms.any_of", required=False)
    if not all_of and not any_of:
        raise ValueError(f"{where}.expected_terms needs all_of or any_of terms")
    sections = _strings(
        entry.get("expected_sections"), f"{where}.expected_sections", required=False
    )
    return ChatQuestion(question, all_of, any_of, sections)


def _quiz_topic(entry: Any, index: int) -> QuizTopic:
    where = f"quiz[{index}]"
    entry = _mapping(entry, where, _QUIZ_KEYS)
    return QuizTopic(
        _text(entry.get("topic"), f"{where}.topic"),
        _strings(entry.get("accepted_terms"), f"{where}.accepted_terms"),
    )


def _entries(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where} must be a non-empty list")
    return value


def parse_script(data: Any) -> DemoScript:
    """Validate the parsed questions file. Raises ValueError naming the first problem."""
    data = _mapping(
        data,
        "the questions file",
        {
            "version",
            "subject",
            "chat",
            "chat_starters",
            "quiz",
            "refusal_phrases",
            "unseen_text_phrases",
            "review_headings",
        },
    )
    if data.get("version") != 1:
        raise ValueError("version must be 1")
    return DemoScript(
        subject=_text(data.get("subject"), "subject"),
        chat=tuple(
            _chat_question(entry, index)
            for index, entry in enumerate(_entries(data.get("chat"), "chat"))
        ),
        chat_starters=_strings(data.get("chat_starters"), "chat_starters"),
        quiz=tuple(
            _quiz_topic(entry, index)
            for index, entry in enumerate(_entries(data.get("quiz"), "quiz"))
        ),
        refusal_phrases=_strings(data.get("refusal_phrases"), "refusal_phrases"),
        unseen_text_phrases=_strings(data.get("unseen_text_phrases"), "unseen_text_phrases"),
        review_headings=_strings(data.get("review_headings"), "review_headings"),
    )


def load_script(path: Path = QUESTIONS_FILE) -> DemoScript:
    """Read and validate docs/demo/scripted_questions.yaml (or another file in its format)."""
    return parse_script(yaml.safe_load(path.read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


def _normalise(text: str) -> str:
    """Straight quotes and single spaces, so a phrase matches across line breaks."""
    return " ".join(text.translate(_QUOTES).split())


@lru_cache(maxsize=1024)
def _phrase_re(phrase: str, not_before_of: bool) -> re.Pattern[str]:
    pattern = rf"(?<!\w){re.escape(_normalise(phrase))}(?!\w)"
    if not_before_of:
        pattern += r"(?!\s+of\b)"
    return re.compile(pattern, re.IGNORECASE)


def find_phrase(
    text: str, phrases: Iterable[str], *, not_before_of: bool = False
) -> tuple[str, str] | None:
    """The first phrase found in ``text`` as whole words, ignoring case, with a snippet.

    With ``not_before_of``, an occurrence followed by "of" does not count.
    """
    normalised = _normalise(text)
    for phrase in phrases:
        match = _phrase_re(phrase, not_before_of).search(normalised)
        if match:
            start = max(0, match.start() - _SNIPPET_CHARS)
            end = min(len(normalised), match.end() + _SNIPPET_CHARS)
            snippet = normalised[start:end]
            prefix = "..." if start else ""
            suffix = "..." if end < len(normalised) else ""
            return phrase, f"{prefix}{snippet}{suffix}"
    return None


def has_phrase(text: str, phrase: str) -> bool:
    return find_phrase(text, [phrase]) is not None


@lru_cache(maxsize=64)
def _heading_re(heading: str) -> re.Pattern[str]:
    return re.compile(
        rf"^[ \t]*(?:#+[ \t]*)?{re.escape(heading)}[ \t]*$", re.IGNORECASE | re.MULTILINE
    )


def is_review_block(source: Mapping[str, Any], headings: Iterable[str]) -> bool:
    """A "Further Reading" source, or one whose preview has a review heading on its own line."""
    if is_reference_section(dict(source)):
        return True
    text = source.get("text")
    return isinstance(text, str) and any(_heading_re(heading).search(text) for heading in headings)


def _source_title(source: Mapping[str, Any]) -> str:
    return str(source.get("section") or source.get("module_title") or "untitled")


def _quoted(values: Iterable[str]) -> str:
    return ", ".join(f'"{value}"' for value in values)


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def _sources(response: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    sources = response.get("sources")
    if not isinstance(sources, list):
        return []
    return [source for source in sources if isinstance(source, Mapping)]


def _answer(response: Mapping[str, Any]) -> str:
    answer = response.get("answer")
    return answer if isinstance(answer, str) else ""


def chat_shape_failures(item: str, response: Mapping[str, Any]) -> list[Failure]:
    """The checks the gate made before #361: an answer, a source and an expanded concept."""
    failures = []
    if len(_answer(response).strip()) < MIN_ANSWER_CHARS:
        failures.append(Failure(item, RULE_SHAPE, "KG-RAG answer is missing or too short"))
    if not _sources(response):
        failures.append(Failure(item, RULE_SHAPE, "KG-RAG answer returned no citations"))
    if not response.get("expanded_concepts"):
        failures.append(Failure(item, RULE_SHAPE, "KG-RAG answer returned no expanded concepts"))
    return failures


def refusal_sentence(answer: str) -> str | None:
    """The first sentence that the refusal heuristic of scripts/evaluate_rag.py flags.

    The heuristic checks each sentence on its own, so an answer is flagged exactly when one of
    its sentences is.
    """
    for sentence in _SENTENCE_BREAK_RE.split(answer):
        if sentence.strip() and _looks_like_refusal(sentence):
            return sentence
    return None


def _shortened(text: str, limit: int = _SENTENCE_CHARS) -> str:
    text = _normalise(text)
    return text if len(text) <= limit else f"{text[:limit]}..."


def refusal_failures(item: str, answer: str, phrases: Iterable[str]) -> list[Failure]:
    """A refusal or hedge phrase from the questions file, else a sentence the heuristic flags."""
    found = find_phrase(answer, phrases)
    if found is not None:
        phrase, snippet = found
        return [Failure(item, RULE_REFUSAL, f'the answer says "{phrase}": "{snippet}"')]
    sentence = refusal_sentence(answer)
    if sentence is not None:
        return [
            Failure(
                item,
                RULE_REFUSAL,
                f'the answer declines for lack of support: "{_shortened(sentence)}"',
            )
        ]
    return []


def expected_term_failures(item: str, answer: str, question: ChatQuestion) -> list[Failure]:
    failures = []
    missing = [term for term in question.all_of if not has_phrase(answer, term)]
    if missing:
        failures.append(
            Failure(item, RULE_EXPECTED_TERMS, f"the answer does not name {_quoted(missing)}")
        )
    if question.any_of and find_phrase(answer, question.any_of) is None:
        failures.append(
            Failure(
                item,
                RULE_EXPECTED_TERMS,
                f"the answer names none of {_quoted(question.any_of)}",
            )
        )
    return failures


def expected_section_failures(
    item: str, sources: Sequence[Mapping[str, Any]], question: ChatQuestion
) -> list[Failure]:
    if not question.expected_sections or any(
        source_matches(source, expected)
        for source in sources
        for expected in question.expected_sections
    ):
        return []
    cited = _quoted(_source_title(source) for source in sources) or "none"
    return [
        Failure(
            item,
            RULE_EXPECTED_SECTIONS,
            f"no source is from {_quoted(question.expected_sections)}; the sources are {cited}",
        )
    ]


def reference_source_failures(
    item: str, sources: Sequence[Mapping[str, Any]], headings: Iterable[str]
) -> list[Failure]:
    """Half or more of the sources are "Further Reading" or review blocks."""
    headings = tuple(headings)
    flagged = [source for source in sources if is_review_block(source, headings)]
    if not sources or 2 * len(flagged) < len(sources):
        return []
    return [
        Failure(
            item,
            RULE_REFERENCE_SOURCES,
            f"{len(flagged)} of {len(sources)} sources are Further Reading or review blocks: "
            f"{_quoted(_source_title(source) for source in flagged)}",
        )
    ]


def check_chat_question(
    question: ChatQuestion, response: Mapping[str, Any], script: DemoScript
) -> list[Failure]:
    """Every rule for a scripted chat question."""
    item = chat_item(question.question)
    answer = _answer(response)
    sources = _sources(response)
    return [
        *chat_shape_failures(item, response),
        *refusal_failures(item, answer, script.refusal_phrases),
        *expected_term_failures(item, answer, question),
        *expected_section_failures(item, sources, question),
        *reference_source_failures(item, sources, script.review_headings),
    ]


def check_chat_starter(
    question: str, response: Mapping[str, Any], script: DemoScript
) -> list[Failure]:
    """A chat starter only must not get a refusal (#340)."""
    return refusal_failures(starter_item(question), _answer(response), script.refusal_phrases)


def _quiz_label(number: int, text: str) -> str:
    return f'question {number} "{text}"'


def _string_field(value: Any, key: str) -> str:
    """``value[key]`` when ``value`` is a mapping and that is a string, else ""."""
    field = value.get(key) if isinstance(value, Mapping) else None
    return field if isinstance(field, str) else ""


def check_quiz(topic: QuizTopic, response: Mapping[str, Any], script: DemoScript) -> list[Failure]:
    """The shape, topic and unseen-text rules for every question of a generated quiz."""
    item = quiz_item(topic.topic)
    questions = response.get("questions")
    if not isinstance(questions, list) or not questions:
        return [Failure(item, RULE_SHAPE, "Quiz response returned no questions")]
    topic_terms = (topic.topic, *topic.accepted_terms)
    failures = []
    for number, question in enumerate(questions, start=1):
        text = question.get("text") if isinstance(question, Mapping) else None
        options = question.get("options") if isinstance(question, Mapping) else None
        if not isinstance(text, str) or not text or not isinstance(options, list) or not options:
            failures.append(
                Failure(
                    item, RULE_SHAPE, f"question {number}: Quiz question is missing text or options"
                )
            )
            continue
        label = _quiz_label(number, text)
        option_texts = [_string_field(option, "text") for option in options]
        if not any(find_phrase(field, topic_terms) for field in [text, *option_texts]):
            failures.append(
                Failure(
                    item,
                    RULE_TOPIC,
                    f"{label} names neither the topic nor an accepted term in its text or options",
                )
            )
        fields = [
            ("question", text),
            *((f"option {index}", value) for index, value in enumerate(option_texts, start=1)),
            ("explanation", _string_field(question, "explanation")),
        ]
        for field, value in fields:
            found = find_phrase(value, script.unseen_text_phrases, not_before_of=True)
            if found:
                phrase, snippet = found
                failures.append(
                    Failure(
                        item,
                        RULE_UNSEEN_TEXT,
                        f"{label} refers to a text the student never sees: its {field} says "
                        f'"{phrase}": "{snippet}"',
                    )
                )
    return failures


# ---------------------------------------------------------------------------
# Asking the running API
# ---------------------------------------------------------------------------


def ask_payload(question: str, subject: str) -> dict[str, Any]:
    """The /ask request body for a scripted question or a starter."""
    return {"question": question, "subject": subject, "top_k": CHAT_TOP_K, "use_kg_expansion": True}


def quiz_params(topic: str, subject: str) -> dict[str, str | int]:
    """The /quiz/generate query parameters for a scripted topic."""
    return {"topic": topic, "num_questions": QUIZ_NUM_QUESTIONS, "subject": subject}


def _request(
    client: httpx.Client,
    item: str,
    method: str,
    path: str,
    *,
    report: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> Mapping[str, Any] | Failure:
    """The JSON object a request returned, or a failure of the request rule.

    HTTP 429 is retried up to ``MAX_RATE_LIMIT_RETRIES`` times. Each wait is the response's
    Retry-After header, else its ``retry_after`` window, at most ``MAX_RETRY_WAIT_SECONDS``
    (that cap when the response gives neither).
    """
    retries = 0
    while True:
        try:
            response = client.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            return Failure(item, RULE_REQUEST, f"{method} {path} failed: {error}")
        if response.status_code != 429 or retries >= MAX_RATE_LIMIT_RETRIES:
            break
        wait = _retry_after_seconds(response)
        wait = MAX_RETRY_WAIT_SECONDS if wait is None else min(wait, MAX_RETRY_WAIT_SECONDS)
        retries += 1
        report(
            f"WAIT: {item} was rate limited (HTTP 429); "
            f"retry {retries}/{MAX_RATE_LIMIT_RETRIES} in {wait:.0f}s"
        )
        sleep(wait)
    if response.status_code != 200:
        hint = (
            f" after {retries} retries (rate limited: wait a minute, then run the check again)"
            if response.status_code == 429
            else ""
        )
        return Failure(
            item, RULE_REQUEST, f"{method} {path} returned HTTP {response.status_code}{hint}"
        )
    try:
        body = response.json()
    except ValueError:
        return Failure(item, RULE_REQUEST, f"{method} {path} returned invalid JSON")
    if not isinstance(body, Mapping):
        return Failure(item, RULE_REQUEST, f"{method} {path} did not return a JSON object")
    return body


def run_checks(
    script: DemoScript,
    client: httpx.Client,
    report: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Failure]:
    """Ask every scripted question, starter and quiz topic once; report and return failures.

    Only a rate-limited request (HTTP 429) is sent again.
    """
    failures: list[Failure] = []

    def record(item: str, found: list[Failure]) -> None:
        failures.extend(found)
        if not found:
            report(f"OK: {item}")
        for failure in found:
            report(f"FAIL: {failure}")

    scripted = {entry.question: entry for entry in script.chat}
    for question in dict.fromkeys([*scripted, *script.chat_starters]):
        entry = scripted.get(question)
        item = chat_item(question) if entry else starter_item(question)
        body = _request(
            client,
            item,
            "POST",
            ASK_PATH,
            report=report,
            sleep=sleep,
            json=ask_payload(question, script.subject),
        )
        if isinstance(body, Failure):
            record(item, [body])
        elif entry:
            record(item, check_chat_question(entry, body, script))
        else:
            record(item, check_chat_starter(question, body, script))

    for topic in script.quiz:
        item = quiz_item(topic.topic)
        body = _request(
            client,
            item,
            "POST",
            QUIZ_PATH,
            report=report,
            sleep=sleep,
            params=quiz_params(topic.topic, script.subject),
        )
        record(item, [body] if isinstance(body, Failure) else check_quiz(topic, body, script))
    return failures


def main(
    argv: Sequence[str] | None = None,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(
        description="Ask the scripted demo questions and check what the answers say (#361)."
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("API_URL")
        or f"http://localhost:{os.environ.get('API_PORT') or 8000}",
        help="API base URL (default: $API_URL, else http://localhost:$API_PORT or 8000)",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        default=QUESTIONS_FILE,
        help="questions file (default: docs/demo/scripted_questions.yaml)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="seconds per request (default: %(default)s)",
    )
    args = parser.parse_args(argv)

    try:
        script = load_script(args.questions)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"ERROR: cannot read {args.questions}: {error}", file=sys.stderr)
        return 2

    api_key = os.environ.get("API_KEY", "")
    headers = {"X-API-Key": api_key} if api_key else {}
    with httpx.Client(
        base_url=args.api_url.rstrip("/"),
        timeout=args.timeout,
        headers=headers,
        transport=transport,
    ) as client:
        failures = run_checks(script, client, sleep=sleep)
    if failures:
        print(
            f"{len(failures)} content rule failure(s); the rules are in {args.questions}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
