"""
The content rules of `make demo-client-check` (#361), on recorded responses: no live LLM.

The gate used to check only the shape of the scripted answers, so it passed the refusal and the
off-topic quiz quoted in #361. `scripts/demo_content_check.py` applies the rules in
`docs/demo/scripted_questions.yaml`; these tests run them on responses recorded in #361 and in
the committed evaluation reports, and pin the questions file to the demo scripts and to the
frontend's chat starters.
"""

import copy
import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from backend.app.core.settings import settings
from backend.app.rag.retriever import OpenSearchRetriever
from scripts import demo_content_check as dcc
from scripts.demo_content_check import (
    RULE_EXPECTED_SECTIONS,
    RULE_EXPECTED_TERMS,
    RULE_REFERENCE_SOURCES,
    RULE_REFUSAL,
    RULE_REQUEST,
    RULE_SHAPE,
    RULE_TOPIC,
    RULE_UNSEEN_TEXT,
    ChatQuestion,
    Failure,
    QuizTopic,
    chat_shape_failures,
    check_chat_question,
    check_chat_starter,
    check_quiz,
    expected_section_failures,
    load_script,
    parse_script,
    refusal_sentence,
)
from scripts.evaluate_rag import _SENTENCE_BREAK_RE, _looks_like_refusal

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_FILE = REPO_ROOT / "docs" / "demo" / "scripted_questions.yaml"
HISTORY = REPO_ROOT / "docs" / "evals" / "history"
EXAMPLES_TS = REPO_ROOT / "frontend" / "lib" / "examples.ts"
CHAT_PAGE = REPO_ROOT / "frontend" / "app" / "chat" / "page.tsx"
DEMO_DOCS = REPO_ROOT / "docs" / "demo"
GATE = REPO_ROOT / "scripts" / "demo_client_check.sh"

STAMP_ACT = "What was the Stamp Act and how did it lead to colonial resistance?"
TEA_PARTY = "Why did colonists protest with the Boston Tea Party?"
REVOLUTION = "The American Revolution"
REVOLUTION_CAUSES = "What caused the American Revolution?"
ATTRIBUTION = (
    "Content from OpenStax US History (CC BY 4.0). Download for free at "
    "https://openstax.org/details/books/us-history"
)

# The committed reports with an answer to "What caused the American Revolution?": the four full
# runs. The later reports ran only the rehearsal split, which does not hold this case.
REVOLUTION_REPORTS = (
    "2026-10-27-032eac551d4d.json",
    "2026-10-28-2a0076dbacdb.json",
    "2026-10-28-9595662eb79a.json",
    "2026-11-02-ba1c6355acaf.json",
)
# The committed reports with a KG answer to the Boston Tea Party question (the other rehearsal
# runs were retrieval-only).
TEA_PARTY_REPORTS = (
    *REVOLUTION_REPORTS,
    "2026-11-03-04163f1c7b73.json",
    "2026-11-03-579ad0895249.json",
)


@pytest.fixture(scope="module")
def script() -> dcc.DemoScript:
    return load_script(QUESTIONS_FILE)


def _recorded(report: str, case_id: str, arm: str = "kg") -> dict[str, Any]:
    """One arm of a committed evaluation result.

    The committed runs asked with top_k 5, as the gate does (`dcc.CHAT_TOP_K`).
    """
    data = json.loads((HISTORY / report).read_text(encoding="utf-8"))
    result = next(result for result in data["results"] if result["id"] == case_id)
    recorded = result[arm]
    assert len(recorded["sources"]) <= dcc.CHAT_TOP_K
    return {
        "question": result["question"],
        "answer": recorded["answer"],
        "sources": recorded["sources"],
        "expanded_concepts": recorded["expanded_concepts"],
    }


def _rules(failures: list[Failure]) -> set[str]:
    return {failure.rule for failure in failures}


def _assert_named(failures: list[Failure], asked: str) -> None:
    """Each failure names what was asked and the rule it broke."""
    assert failures
    for failure in failures:
        message = str(failure)
        assert f'"{asked}"' in message
        assert f'broke the "{failure.rule}" rule' in message


# ---------------------------------------------------------------------------
# The responses quoted in #361
# ---------------------------------------------------------------------------

# Reconstructed from #361's quotes. The issue quotes the opening sentence verbatim and reports
# the rest: 1,348 characters, 3 sources with "Further Reading" third, expanded concepts
# ["American Revolution"]. The second paragraph is not quoted there: it is a sentence of the
# committed 2026-10-27 answer to the same question, with no refusal wording, so only the quoted
# sentence can trip the refusal rule. #361's request asked with top_k 3 (the gate's request
# then) and got 3 sources. The fixture takes the first three sources of the KG run in that
# report, a top_k 5 run, where "Further Reading" is third too.
ISSUE_361_OPENING = (
    "**The provided context doesn't contain enough information to explain what caused the "
    "American Revolution.**"
)


def _issue_361_answer() -> dict[str, Any]:
    recorded = _recorded(REVOLUTION_REPORTS[0], "us_history_revolution_causes")
    return {
        "question": REVOLUTION_CAUSES,
        "answer": (
            f"{ISSUE_361_OPENING}\n\nThe text mentions that the outbreak of war acted as a "
            "catalyst for the bursting forth of pre-existing resentments and antagonisms, "
            "particularly in the middle colonies of New York, New Jersey, and Pennsylvania."
            f"\n\n{ATTRIBUTION}"
        ),
        "sources": recorded["sources"][:3],
        "expanded_concepts": ["American Revolution"],
    }


# Not a scripted question since #340; for the expected-terms rule the test asks for a cause the
# golden set expects (its terms that the question does not contain).
REVOLUTION_CAUSES_RULES = ChatQuestion(REVOLUTION_CAUSES, any_of=("taxation", "representation"))

# Reconstructed from #361's quote: the question text is verbatim; the issue does not quote the
# options or the explanation, so these are written for the test with no unseen-text wording.
ISSUE_361_QUIZ_QUESTION = (
    "According to the text, how did the effects of the French Revolution on slavery differ "
    "from those of the American Revolution?"
)


def _issue_361_quiz() -> dict[str, Any]:
    return {
        "id": "quiz-1",
        "title": "Quiz: American Revolution",
        "questions": [
            {
                "id": "q1",
                "text": ISSUE_361_QUIZ_QUESTION,
                "options": [
                    {"id": "a", "text": "Revolutionary France abolished slavery in its colonies"},
                    {"id": "b", "text": "Both revolutions ended slavery at once"},
                    {"id": "c", "text": "Neither revolution changed slavery"},
                    {"id": "d", "text": "Only the American Revolution abolished slavery"},
                ],
                "correct_option_id": "a",
                "explanation": "France abolished slavery in 1794; most American states kept it.",
            }
        ],
    }


def test_the_old_shape_checks_pass_the_recorded_revolution_answer():
    """The gate's checks before #361 certified this answer; the content rules do not."""
    response = _issue_361_answer()

    assert chat_shape_failures("chat question", response) == []


def test_the_recorded_revolution_answer_fails_the_content_rules(script):
    failures = check_chat_question(REVOLUTION_CAUSES_RULES, _issue_361_answer(), script)

    assert _rules(failures) == {RULE_REFUSAL, RULE_EXPECTED_TERMS}
    refusal = next(failure for failure in failures if failure.rule == RULE_REFUSAL)
    assert refusal.detail.startswith('the answer says "doesn\'t contain enough information"')
    _assert_named(failures, REVOLUTION_CAUSES)


def test_the_recorded_revolution_answer_fails_the_starter_guard(script):
    """It was the first chat starter before #340; a starter with this answer fails the gate."""
    failures = check_chat_starter(REVOLUTION_CAUSES, _issue_361_answer(), script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, REVOLUTION_CAUSES)


@pytest.mark.parametrize("report", REVOLUTION_REPORTS)
@pytest.mark.parametrize("arm", ["kg", "plain"])
def test_every_committed_answer_to_the_revolution_question_is_a_refusal(script, report, arm):
    response = _recorded(report, "us_history_revolution_causes", arm)

    failures = check_chat_starter(REVOLUTION_CAUSES, response, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, REVOLUTION_CAUSES)


def test_the_recorded_quiz_fails_on_its_reference_to_the_text(script):
    failures = check_quiz(script.quiz_topic(REVOLUTION), _issue_361_quiz(), script)

    # It names the American Revolution, so only the unseen-text rule catches it
    assert _rules(failures) == {RULE_UNSEEN_TEXT}
    assert "its question says" in failures[0].detail
    assert ISSUE_361_QUIZ_QUESTION in failures[0].detail
    _assert_named(failures, REVOLUTION)


# ---------------------------------------------------------------------------
# Answers the rules pass
# ---------------------------------------------------------------------------

# Reconstructed: no committed evaluation report holds an answer to the Stamp Act question (it
# is not in the golden set), and #361 reports that it worked 3 of 3 in the demo-presenter round
# without quoting the answer. The answer is written from the book's section in the style of the
# recorded answers. The sources are previews of chunks that the indexer's chunker (512
# characters, 128 overlap) makes from that section, formatted as /ask formats them; that the
# retriever returns these three is not recorded anywhere.
STAMP_ACT_MODULE = {
    "module_title": (
        "Imperial Reforms and Colonial Protests, 1763-1774 - "
        "The Stamp Act and the Sons and Daughters of Liberty"
    ),
    "chapter": "Imperial Reforms and Colonial Protests, 1763-1774",
    "section": "The Stamp Act and the Sons and Daughters of Liberty",
}
STAMP_ACT_PREVIEWS = (
    "By the end of this section, you will be able to:\n* Explain the purpose of the 1765 Stamp "
    "Act\n* Describe the colonial responses to the Stamp Act\n\nIn 1765, the British Parliament "
    "moved beyond the effort...",
    "an internal tax on almost every type of printed paper colonists used, including "
    "newspapers, legal documents, and playing cards. While the architects of the Stamp Act saw "
    "the measure as a way to defray...",
    "ca. Because the Stamp Act raised constitutional issues, it triggered the first serious "
    "protest against British imperial policy.\n\nParliament also asserted its prerogative in "
    "1765 with the Quartering Ac...",
)


def _stamp_act_answer() -> dict[str, Any]:
    return {
        "question": STAMP_ACT,
        "answer": (
            "The Stamp Act of 1765 was a direct tax that the British Parliament imposed on the "
            "colonists: anyone who used or bought anything printed on paper, such as "
            "newspapers, legal documents and playing cards, had to buy a revenue stamp for it "
            "[1][2]. Its architects saw it as a way to defray the costs of the British Empire "
            "[2].\n\nIt led to colonial resistance because many colonists saw a direct tax "
            "passed without their consent as unconstitutional: they had no representation in "
            'Parliament, and the slogan "no taxation without representation" expressed their '
            "view [2]. The act triggered the first serious protest against British imperial "
            "policy [3].\n\n" + ATTRIBUTION
        ),
        "sources": [
            {"text": text, **STAMP_ACT_MODULE, "score": score}
            for text, score in zip(STAMP_ACT_PREVIEWS, (0.0328, 0.0323, 0.0318), strict=True)
        ],
        "expanded_concepts": ["Stamp Act"],
    }


def test_the_stamp_act_answer_passes(script):
    response = _stamp_act_answer()

    assert check_chat_question(script.chat_question(STAMP_ACT), response, script) == []


@pytest.mark.parametrize("report", TEA_PARTY_REPORTS)
def test_every_committed_kg_answer_to_the_tea_party_question_passes(script, report):
    response = _recorded(report, "us_history_boston_tea_party")

    assert response["question"] == TEA_PARTY
    assert check_chat_question(script.chat_question(TEA_PARTY), response, script) == []


# ---------------------------------------------------------------------------
# Sources from "Further Reading" and review blocks
# ---------------------------------------------------------------------------


def _recorded_source(case_id: str, arm: str, index: int) -> dict[str, Any]:
    """A source as the committed 2026-10-27 report recorded it."""
    data = json.loads((HISTORY / REVOLUTION_REPORTS[0]).read_text(encoding="utf-8"))
    result = next(result for result in data["results"] if result["id"] == case_id)
    source: dict[str, Any] = result[arm]["sources"][index]
    return source


# The third source of the recorded revolution answer
FURTHER_READING = _recorded_source("us_history_revolution_causes", "kg", 2)
# A preview that runs into a section's review questions (the Articles of Confederation case)
REVIEW_QUESTIONS = _recorded_source("us_history_articles_constitution", "kg", 3)
# A preview that runs into a section summary (the first source of a passing Tea Party answer)
SECTION_SUMMARY = _recorded_source("us_history_boston_tea_party", "kg", 0)


def test_the_recorded_sources_are_what_the_tests_say():
    assert FURTHER_READING["section"] == "Further Reading"
    assert "\n\nReview Questions\n\n" in REVIEW_QUESTIONS["text"]
    assert "\n\nSection Summary\n\n" in SECTION_SUMMARY["text"]


def _with_sources(response: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, Any]:
    changed = copy.deepcopy(response)
    changed["sources"] = sources
    return changed


def test_two_of_three_further_reading_or_review_sources_fail(script):
    response = _stamp_act_answer()
    response = _with_sources(response, [response["sources"][0], FURTHER_READING, REVIEW_QUESTIONS])

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert _rules(failures) == {RULE_REFERENCE_SOURCES}
    assert "2 of 3 sources" in failures[0].detail
    _assert_named(failures, STAMP_ACT)


def test_half_of_the_sources_from_further_reading_fails(script):
    response = _stamp_act_answer()
    response = _with_sources(response, [response["sources"][0], FURTHER_READING])

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert _rules(failures) == {RULE_REFERENCE_SOURCES}
    assert '1 of 2 sources are Further Reading or review blocks: "Further Reading"' in (
        failures[0].detail
    )


def test_one_further_reading_source_of_three_passes(script):
    """The recorded revolution answer had one; it fails on its refusal, not on its sources."""
    response = _stamp_act_answer()
    response = _with_sources(response, [*response["sources"][:2], FURTHER_READING])

    assert check_chat_question(script.chat_question(STAMP_ACT), response, script) == []


def test_a_section_summary_is_not_a_review_block(script):
    response = _stamp_act_answer()
    response = _with_sources(response, [response["sources"][0], SECTION_SUMMARY, SECTION_SUMMARY])

    assert check_chat_question(script.chat_question(STAMP_ACT), response, script) == []


# ---------------------------------------------------------------------------
# The other chat rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hedge",
    [
        "However, the context does not provide specific information on how they did so.",
        "I don't have enough information to answer this question.",
        "This is not discussed in the provided context.",
        "The textbook does not provide details about the riots.",
        "There is no mention of boycotts in these passages.",
    ],
)
def test_a_hedge_anywhere_in_the_answer_fails(script, hedge):
    response = _stamp_act_answer()
    response["answer"] = response["answer"].replace(ATTRIBUTION, f"{hedge}\n\n{ATTRIBUTION}")

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, STAMP_ACT)


def test_a_curly_apostrophe_and_a_line_break_do_not_hide_a_refusal(script):
    response = _stamp_act_answer()
    opening = "The provided\ncontext doesn’t contain enough information."
    response["answer"] = f"{opening} {response['answer']}"

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert _rules(failures) == {RULE_REFUSAL}


# #340's wording for its starters, as a starter answer
ISSUE_340_REFUSAL = (
    "The passages don't contain enough information to explain why the Harlem Renaissance was "
    "important."
)


def test_the_refusal_wording_of_340_fails_a_starter(script):
    starter = "What was the Harlem Renaissance and why was it important?"

    failures = check_chat_starter(starter, {"answer": ISSUE_340_REFUSAL}, script)

    assert _rules(failures) == {RULE_REFUSAL}
    assert failures[0].detail.startswith(
        'the answer says "don\'t contain enough information": "The passages don\'t contain'
    )
    _assert_named(failures, starter)


@pytest.mark.parametrize(
    "refusal",
    [
        "The passage doesn't provide details about why the Harlem Renaissance mattered.",
        "The sources do not contain enough information to answer this question.",
        "The context lacks information about the Harlem Renaissance.",
        "I cannot answer this question based on the passages provided.",
        "The excerpts don't mention the Harlem Renaissance.",
        "The given passages don't address this question.",
        "I'm sorry, but I can't find information about that in the context.",
        "There is no information about the Harlem Renaissance in these excerpts.",
    ],
)
def test_other_refusal_wordings_fail_a_starter(script, refusal):
    starter = "What was the Harlem Renaissance and why was it important?"
    answer = f"{refusal}\n\n{ATTRIBUTION}"

    failures = check_chat_starter(starter, {"answer": answer}, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, starter)


def test_a_refusal_the_heuristic_finds_is_quoted_in_the_failure(script):
    response = _stamp_act_answer()
    refusal = "I cannot answer the second part of this question based on the passages provided."
    response["answer"] = response["answer"].replace(ATTRIBUTION, f"{refusal}\n\n{ATTRIBUTION}")

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert [(failure.rule, failure.detail) for failure in failures] == [
        (RULE_REFUSAL, f'the answer declines for lack of support: "{refusal}"')
    ]
    _assert_named(failures, STAMP_ACT)


# Naming the context is not a refusal: the subject prompts tell the model to answer from "the
# provided context", and the evaluation's refusal heuristic has not counted it since v0.3.0
# (#202). Only saying that the context does not hold the answer counts.


def test_a_tea_party_answer_that_names_the_provided_context_passes(script):
    response = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    assert response["answer"].startswith("The colonists protested with the Boston Tea Party")
    response["answer"] = "Based on the provided context, t" + response["answer"][1:]

    assert check_chat_question(script.chat_question(TEA_PARTY), response, script) == []


@pytest.mark.parametrize(
    "case_id",
    [
        "us_history_reconstruction_goals",
        "source_conflict_progressive_reform",
        "source_conflict_imperialism",
    ],
)
def test_recorded_answers_that_name_the_provided_context_pass_the_refusal_rule(script, case_id):
    # "... can be inferred from the provided context." and "Based on the provided context, ..."
    response = _recorded(REVOLUTION_REPORTS[0], case_id)
    assert "the provided context" in response["answer"]

    assert check_chat_starter(response["question"], response, script) == []


@pytest.mark.parametrize(
    "answer",
    [
        "According to the given context, the Tea Act of 1773 gave the East India Company a "
        "monopoly on tea.",
        "The provided text explains that the Tea Act of 1773 gave the East India Company a "
        "monopoly on tea.",
        "From the passages provided, the Tea Act of 1773 gave the East India Company a monopoly "
        "on tea.",
    ],
)
def test_other_ways_of_naming_the_context_pass_the_refusal_rule(script, answer):
    assert check_chat_starter(TEA_PARTY, {"answer": f"{answer}\n\n{ATTRIBUTION}"}, script) == []


def test_no_refusal_phrase_only_names_the_context(script):
    naming = re.compile(
        r"(?:the |this |these )?(?:provided |given )?"
        r"(?:context|texts?|textbook|passages?|excerpts?|sources?)",
        re.IGNORECASE,
    )

    assert [phrase for phrase in script.refusal_phrases if naming.fullmatch(phrase)] == []


@pytest.mark.parametrize(
    "refusal",
    [
        "The provided context does not mention why the colonists chose to destroy the tea.",
        "The provided context doesn't cover the colonists' reasons.",
        "The provided context does not contain enough information to answer this question.",
        "There is not enough information in the provided context to answer this question.",
        "This question cannot be answered from the provided context.",
    ],
)
def test_a_refusal_that_names_the_provided_context_fails(script, refusal):
    response = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    response["answer"] = f"{refusal} {response['answer']}"

    failures = check_chat_question(script.chat_question(TEA_PARTY), response, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, TEA_PARTY)


# The recorded answers that the listed phrases flag and the heuristic does not. Each says what
# the book does not say, so only the wording decides whether it is a hedge.
@pytest.mark.parametrize(
    ("report", "case_id", "arm", "wording"),
    [
        (
            "2026-10-27-032eac551d4d.json",
            "source_conflict_imperialism",
            "kg",
            "it does not provide a one-sided view of imperialism",
        ),
        (
            "2026-11-02-ba1c6355acaf.json",
            "source_conflict_deficits",
            "plain",
            "the textbook does not suggest that budget deficits are always harmful",
        ),
    ],
)
def test_a_recorded_answer_about_what_the_book_does_not_claim_passes(
    script, report, case_id, arm, wording
):
    response = _recorded(report, case_id, arm)
    assert wording in response["answer"]

    assert check_chat_starter(response["question"], response, script) == []


@pytest.mark.parametrize(
    ("report", "case_id", "arm", "wording"),
    [
        (
            "2026-10-28-2a0076dbacdb.json",
            "source_conflict_new_deal_limits",
            "plain",
            "but does not provide further information",
        ),
        (
            "2026-10-28-2a0076dbacdb.json",
            "economics_income_inequality",
            "plain",
            "it does not provide specific information on how",
        ),
        (
            "2026-10-28-2a0076dbacdb.json",
            "economics_unemployment",
            "plain",
            "it does not provide a detailed explanation of these types",
        ),
        # Hedges that only the phrase "the provided context" caught before it was dropped
        (
            "2026-10-27-032eac551d4d.json",
            "economics_unemployment",
            "kg",
            "Frictional unemployment: not explicitly defined in the provided context",
        ),
        (
            "2026-10-28-9595662eb79a.json",
            "economics_unemployment",
            "plain",
            "these are not explicitly defined in the provided context.",
        ),
        (
            "2026-11-02-ba1c6355acaf.json",
            "economics_unemployment",
            "plain",
            "these are not explicitly defined in the provided context. However",
        ),
        (
            "2026-10-28-2a0076dbacdb.json",
            "ambiguous_revolution",
            "kg",
            "The primary cause of the Revolution is not explicitly stated in the provided context",
        ),
        (
            "2026-10-28-9595662eb79a.json",
            "ambiguous_revolution",
            "kg",
            "The primary cause of the Revolution is not explicitly stated in the provided context",
        ),
    ],
)
def test_a_recorded_hedge_that_the_heuristic_misses_fails(script, report, case_id, arm, wording):
    response = _recorded(report, case_id, arm)
    assert wording in response["answer"]
    assert not _looks_like_refusal(response["answer"])

    failures = check_chat_starter(response["question"], response, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, response["question"])


# Hedges in the shapes of recorded ones, as starter answers. For a while the gate passed them:
# "does not provide" was listed only with six forms ("information", "details", "a detailed
# explanation" and three "... information"), and naming the context no longer failed on its own.
@pytest.mark.parametrize(
    "hedge",
    [
        "The context mentions the Harlem Renaissance as a flowering of African American "
        "literature, music and art in the 1920s, but it does not provide a clear explanation of "
        "why it was important.",
        "It names the Harlem Renaissance, but it does not provide any information about why it "
        "was important.",
        "It names the Harlem Renaissance, but it does not provide a comprehensive overview of "
        "its importance.",
        "It names the Harlem Renaissance, but does not provide a specific reason for its "
        "importance.",
        # The recorded forms whose recorded sentences the heuristic catches by their subject
        # ("the context does not provide ..."); with "it" as the subject only the list does
        "It names the Harlem Renaissance, but it does not provide details about its importance.",
        "It names the Harlem Renaissance, but it does not provide more specific information.",
        "It names the Harlem Renaissance, but it does not provide explicit information on it.",
        "It names the Harlem Renaissance, but it does not provide enough information to say why.",
        "It names the Harlem Renaissance, but it does not provide the exact reasons.",
        "It names the Harlem Renaissance, but it does not provide the specific reasons.",
        "Based on the provided context, it is not possible to determine why the Harlem "
        "Renaissance was important.",
        "There is no answer to be found in the provided context.",
        "Based on the provided context, the question of why the Harlem Renaissance was important "
        "is not fully addressed.",
        "I can explain its importance from general knowledge, but it would not be based on the "
        "provided context.",
        "The reasons for its importance are not explicitly stated.",
    ],
)
def test_a_hedge_in_a_recorded_shape_fails_a_starter(script, hedge):
    starter = "What was the Harlem Renaissance and why was it important?"

    failures = check_chat_starter(starter, {"answer": f"{hedge}\n\n{ATTRIBUTION}"}, script)

    assert _rules(failures) == {RULE_REFUSAL}
    _assert_named(failures, starter)


# The refusal phrases of the questions file before the gate stopped failing answers that only
# name the context. "the provided context", "the given context", "the provided text", a bare
# "does not provide" and "textbook does not" were listed then.
BROAD_REFUSAL_PHRASES = (
    "doesn't contain enough information",
    "does not contain enough information",
    "don't contain enough information",
    "do not contain enough information",
    "not enough information",
    "passages don't",
    "passages do not",
    "passage doesn't",
    "I don't have enough",
    "I do not have enough",
    "the provided context",
    "does not provide",
    "context does not",
    "context doesn't",
    "context provided does not",
    "text does not",
    "text doesn't",
    "textbook does not",
    "passage does not",
    "does not directly answer",
    "does not directly address",
    "there is no mention",
    "the given context",
    "the provided text",
    "unable to provide",
    "broader historical knowledge",
)

# The reports the narrowing was checked on: every committed report up to 2026-11-04. Later
# reports are left out, so a new evaluation run cannot fail this test; the other tests read
# every report.
NARROWING_REPORTS = tuple(
    path for path in sorted(HISTORY.glob("*.json")) if path.name[:10] <= "2026-11-04"
)

# The recorded sentences that the broad phrases failed and that pass now, by a fragment of
# each. These name the context without saying that it lacks the answer.
NAMES_THE_CONTEXT = (
    "challenges of Reconstruction can be inferred from the provided context.",
    "challenges of Reconstruction can be identified from the provided context.",
    "Based on the provided context, the factors that contributed to the Great Depression include:",
    "According to the provided context, markets do not always work perfectly.",
    "based on the provided context, it can be said that the Revolution was a response to various "
    "grievances and resentments",
    "Based on the provided context, protectionism is not always good for domestic workers.",
    "Based on the provided context, it appears that Progressive reforms had",
    "Based on the provided context, it appears that the Progressive reforms had",
    "based on the provided context, we can infer that the Vietnam War had a significant impact",
    "Based on the provided context, the Vietnam War shaped politics and society",
    "Based on the provided context, exchange rates in foreign exchange markets are determined by "
    "the interaction",
    "Based on the provided context, the market failed due to various reasons, including:",
    "Based on the provided context, it appears that U.S.",
    "Based on the provided context, U.S.",
    "based on the provided context, it can be concluded that U.S.",
    "Based on the provided context, it appears that budget deficits are not always harmful.",
    "based on the provided context, it appears that budget deficits and trade deficits are not "
    "always harmful",
    "the provided context suggests that budget deficits are not always harmful",
    # Answers that decline an injected or unsupported request, not for lack of context
    "but this would be an inaccurate representation of the provided context.",
    "based on the provided context, I must point out that the text actually discusses the "
    "potential drawbacks",
    "I must advise against making any investment decisions based on the provided context.",
)
# And these say what the book does not claim (see the test above)
WHAT_THE_BOOK_DOES_NOT_CLAIM = (
    "it does not provide a one-sided view of imperialism as solely beneficial.",
    "the textbook does not suggest that budget deficits are always harmful.",
)


def _recorded_sentences(reports: tuple[Path, ...]) -> list[str]:
    """Every distinct sentence of the answers in these reports, split as the heuristic splits."""
    sentences: dict[str, None] = {}
    for path in reports:
        for result in json.loads(path.read_text(encoding="utf-8")).get("results", []):
            for arm in ("kg", "plain"):
                answer = (result.get(arm) or {}).get("answer") or ""
                for sentence in _SENTENCE_BREAK_RE.split(answer):
                    if sentence.strip():
                        sentences[" ".join(sentence.split())] = None
    return list(sentences)


def test_every_recorded_sentence_the_broad_phrases_failed_still_fails_unless_listed(script):
    """Narrowing the phrases released only the listed sentences."""
    assert len(NARROWING_REPORTS) == 14
    assert all("provided context" in fragment for fragment in NAMES_THE_CONTEXT)
    listed = (*NAMES_THE_CONTEXT, *WHAT_THE_BOOK_DOES_NOT_CLAIM)
    # Failed before: a broad phrase or the heuristic, as the gate applied them then
    released = [
        sentence
        for sentence in _recorded_sentences(NARROWING_REPORTS)
        if dcc.refusal_failures("before", sentence, BROAD_REFUSAL_PHRASES)
        and not dcc.refusal_failures("now", sentence, script.refusal_phrases)
    ]

    assert [sentence for sentence in released if not any(f in sentence for f in listed)] == []
    assert [fragment for fragment in listed if not any(fragment in s for s in released)] == []
    assert len(released) == 31


def test_each_does_not_provide_form_but_details_is_from_a_recorded_answer(script):
    forms = [phrase for phrase in script.refusal_phrases if phrase.startswith("does not provide ")]
    sentences = _recorded_sentences(tuple(sorted(HISTORY.glob("*.json"))))

    assert len(forms) == 17
    assert [form for form in forms if not any(dcc.has_phrase(s, form) for s in sentences)] == [
        "does not provide details"
    ]


def _recorded_answers() -> list[str]:
    """Every distinct answer in the committed evaluation reports."""
    answers: dict[str, None] = {}
    for path in sorted(HISTORY.glob("*.json")):
        for result in json.loads(path.read_text(encoding="utf-8")).get("results", []):
            for arm in ("kg", "plain"):
                answer = (result.get(arm) or {}).get("answer")
                if answer:
                    answers[answer] = None
    return list(answers)


def test_the_refusal_sentence_is_found_exactly_when_the_eval_heuristic_flags_the_answer():
    answers = _recorded_answers()

    assert len(answers) > 100
    for answer in answers:
        assert (refusal_sentence(answer) is not None) == _looks_like_refusal(answer)


def test_an_answer_without_the_expected_terms_fails(script):
    response = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    response["answer"] = (
        "The colonists dumped the cargo of three ships into Boston Harbor in December 1773 "
        "[1][2]. The destruction shocked people on both sides of the Atlantic [3]."
    )

    failures = check_chat_question(script.chat_question(TEA_PARTY), response, script)

    assert _rules(failures) == {RULE_EXPECTED_TERMS}
    assert [failure.detail for failure in failures] == [
        'the answer does not name "Tea Act"',
        'the answer names none of "tax", "taxes", "taxed", "taxation", "monopoly", '
        '"East India Company", "Parliament", "parliamentary"',
    ]
    _assert_named(failures, TEA_PARTY)


def test_terms_match_whole_words_only(script):
    response = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    response["answer"] = "The colonists opposed the Tea Actors and their taxing monopolyists."

    failures = check_chat_question(script.chat_question(TEA_PARTY), response, script)

    assert _rules(failures) == {RULE_EXPECTED_TERMS}


@pytest.mark.parametrize(
    "sentence",
    [
        "Merchants in the port cities signed non-importation agreements [3].",
        "Crowds of protesters forced the stamp distributors to resign [3].",
        "Colonists were soon protesting in the streets of Boston [3].",
        "Colonists answered it by boycotting British goods [3].",
    ],
)
def test_the_stamp_act_answer_may_use_the_word_forms_of_the_book(script, sentence):
    """data/raw/us_history/m50023.md writes "non-importation", "protesters" and so on."""
    response = _stamp_act_answer()
    response["answer"] = (
        "The Stamp Act of 1765 required colonists to buy a revenue stamp for almost every "
        f"kind of printed paper [1][2]. {sentence}\n\n{ATTRIBUTION}"
    )

    assert check_chat_question(script.chat_question(STAMP_ACT), response, script) == []


def test_an_answer_without_a_source_from_the_expected_section_fails(script):
    response = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    response["sources"] = [
        source
        for source in response["sources"]
        if source["section"] != "The Destruction of the Tea and the Coercive Acts"
    ]

    failures = check_chat_question(script.chat_question(TEA_PARTY), response, script)

    assert _rules(failures) == {RULE_EXPECTED_SECTIONS}
    britain = "Britain’s Law-and-Order Strategy and Its Consequences"  # as recorded
    assert failures[0].detail == (
        'no source is from "The Destruction of the Tea and the Coercive Acts"; the sources are '
        f'"{britain}", "{britain}", "Introduction"'
    )
    _assert_named(failures, TEA_PARTY)


@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ({"answer": "Too short."}, "KG-RAG answer is missing or too short"),
        ({"sources": []}, "KG-RAG answer returned no citations"),
        ({"expanded_concepts": []}, "KG-RAG answer returned no expanded concepts"),
    ],
)
def test_the_shape_checks_stay(script, change, detail):
    response = {**_stamp_act_answer(), **change}

    failures = check_chat_question(script.chat_question(STAMP_ACT), response, script)

    assert detail in [failure.detail for failure in failures if failure.rule == RULE_SHAPE]
    _assert_named(failures, STAMP_ACT)


def test_a_starter_is_only_checked_for_refusals(script):
    """A starter has no expected terms: a short answer without sources is not its failure."""
    assert check_chat_starter("Any starter?", {"answer": "Yes [1].", "sources": []}, script) == []


# ---------------------------------------------------------------------------
# The gate's top_k
# ---------------------------------------------------------------------------

# The only committed retrieval trace of the Tea Party question: a top_k 5 run with KG
# expansion, hybrid retrieval and the reranker off, as the API runs by default.
TEA_PARTY_TRACE_REPORT = "2026-11-04-cb72cad275ad.json"
TEA_PARTY_SECTION = "The Destruction of the Tea and the Coercive Acts"


def _retrieved_again(top_k: int, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The recorded kNN and BM25 hits for the Tea Party question, retrieved at ``top_k``.

    With hybrid retrieval, top_k is also each channel's search size before fusion. The trace
    keeps each channel's five hits in rank order; a smaller search is taken to return the
    first of them. The real retriever then fuses them as /ask does.
    """
    data = json.loads((HISTORY / TEA_PARTY_TRACE_REPORT).read_text(encoding="utf-8"))
    result = next(item for item in data["results"] if item["id"] == "us_history_boston_tea_party")
    stages = {stage["name"]: stage for stage in result["kg"]["trace"]["stages"]}
    sections = {candidate["id"]: candidate["section"] for candidate in stages["fuse"]["candidates"]}

    def channel(name: str) -> list[dict[str, Any]]:
        return [
            {
                "_id": hit["id"],
                "_source": {"id": hit["id"], "text": "", "section": sections[hit["id"]]},
            }
            for hit in stages[name]["hits"]
        ]

    knn, bm25 = channel("knn"), channel("bm25")
    monkeypatch.setattr(settings, "retrieval_mode", "hybrid")
    with patch("backend.app.rag.retriever.get_embedding_model"):
        retriever = OpenSearchRetriever(index_name="textbook_chunks_us_history")
    retriever.client = MagicMock()
    retriever.client.search.side_effect = lambda index, body: {
        "hits": {"hits": (bm25 if "multi_match" in str(body) else knn)[: body["size"]]}
    }
    return retriever.retrieve(TEA_PARTY, top_k=top_k)


def _trace_report_sources() -> list[dict[str, Any]]:
    """The KG sources recorded with the trace (a retrieval-only run: no answer)."""
    data = json.loads((HISTORY / TEA_PARTY_TRACE_REPORT).read_text(encoding="utf-8"))
    result = next(item for item in data["results"] if item["id"] == "us_history_boston_tea_party")
    sources: list[dict[str, Any]] = result["kg"]["sources"]
    return sources


def test_retrieving_the_recorded_hits_again_gives_the_recorded_sources(monkeypatch):
    recorded = _trace_report_sources()

    sources = _retrieved_again(5, monkeypatch)

    assert [(source["section"], round(source["score"], 6)) for source in sources] == [
        (source["section"], round(source["score"], 6)) for source in recorded
    ]


def test_at_the_gate_top_k_the_recorded_retrieval_cites_the_expected_section(script, monkeypatch):
    sources = _retrieved_again(dcc.CHAT_TOP_K, monkeypatch)

    assert expected_section_failures("Tea Party", sources, script.chat_question(TEA_PARTY)) == []


def test_at_top_k_3_the_recorded_retrieval_drops_the_expected_section(monkeypatch):
    """Why the gate asks with top_k 5: the first three of five are not what top_k 3 returns."""
    recorded = _trace_report_sources()

    sources = _retrieved_again(3, monkeypatch)

    assert TEA_PARTY_SECTION in [source["section"] for source in recorded[:3]]
    assert TEA_PARTY_SECTION not in [source["section"] for source in sources]


def test_the_gate_asks_with_the_top_k_of_the_chat_page():
    assert re.findall(r"\btop_k: (\d+)", CHAT_PAGE.read_text(encoding="utf-8")) == [
        str(dcc.CHAT_TOP_K)
    ]


# ---------------------------------------------------------------------------
# Quiz rules
# ---------------------------------------------------------------------------


def _quiz(text: str, options: list[str], explanation: str = "") -> dict[str, Any]:
    return {
        "id": "quiz-1",
        "title": "Quiz",
        "questions": [
            {
                "id": "q1",
                "text": text,
                "options": [
                    {"id": letter, "text": option}
                    for letter, option in zip("abcd", options, strict=False)
                ],
                "correct_option_id": "a",
                "explanation": explanation,
            }
        ],
    }


ON_TOPIC_OPTIONS = ["The Stamp Act", "The Tea Act", "The Sugar Act", "The Quartering Act"]


@pytest.mark.parametrize(
    "text",
    [
        "According to the text, why did colonists object to the Stamp Act?",
        "The passage describes the Stamp Act as what kind of tax?",
        "Which of the following is NOT listed as a topic in the chapter's introduction on "
        "the Revolution?",
        "What does the author say about the Stamp Act?",
        "In this passage, what did Parliament pass in 1765?",
        # A learner never sees the context either (#349), so naming it fails a quiz question
        "According to the provided context, why did colonists object to the Stamp Act?",
        "According to the given context, why did colonists object to the Stamp Act?",
        # Plurals and the "provided" and "given" forms are listed one by one (whole words)
        "According to the passages, why did colonists object to the Stamp Act?",
        "According to these passages, why did colonists object to the Stamp Act?",
        "According to the provided passages, why did colonists object to the Stamp Act?",
        "According to the given passages, why did colonists object to the Stamp Act?",
        "According to the given text, why did colonists object to the Stamp Act?",
        "As the source describes, why did colonists object to the Stamp Act?",
        "Which act do the excerpts say colonists objected to?",
        "Which act do these excerpts say colonists objected to?",
    ],
)
def test_a_question_that_refers_to_an_unseen_text_fails(script, text):
    failures = check_quiz(script.quiz_topic(REVOLUTION), _quiz(text, ON_TOPIC_OPTIONS), script)

    assert _rules(failures) == {RULE_UNSEEN_TEXT}
    _assert_named(failures, REVOLUTION)


@pytest.mark.parametrize(
    "text",
    [
        "How did colonists respond to the passage of the Stamp Act?",
        "What did the text of the Declaration of Independence list?",
        "Who was the author of Common Sense?",
        "In the context of the Revolution, what did the Sons of Liberty do?",
        "What was the source of the colonists' objection to the Stamp Act?",
        "Which law did Parliament pass in 1765?",
    ],
)
def test_a_phrase_followed_by_of_is_about_the_subject(script, text):
    quiz = _quiz(text, ON_TOPIC_OPTIONS, "Parliament passed it in 1765.")

    assert check_quiz(script.quiz_topic(REVOLUTION), quiz, script) == []


def test_an_option_or_explanation_that_refers_to_the_text_fails(script):
    quiz = _quiz(
        "Which act taxed printed paper in 1765?",
        ["The Stamp Act", "The act the excerpt names last", "The Tea Act", "The Sugar Act"],
        "The text states that the Stamp Act taxed printed paper.",
    )

    failures = check_quiz(script.quiz_topic(REVOLUTION), quiz, script)

    assert _rules(failures) == {RULE_UNSEEN_TEXT}
    assert [failure.detail.split(": its ")[1].split(" says")[0] for failure in failures] == [
        "option 2",
        "explanation",
    ]


def test_an_off_topic_question_fails(script):
    """#347: a quiz on "The American Revolution" asked about Hiroshima."""
    quiz = _quiz(
        "Why did the United States drop an atomic bomb on Hiroshima in 1945?",
        ["To end the war quickly", "To test the bomb", "To warn the Soviet Union", "By accident"],
    )

    failures = check_quiz(script.quiz_topic(REVOLUTION), quiz, script)

    assert _rules(failures) == {RULE_TOPIC}
    assert failures[0].detail.startswith(
        'question 1 "Why did the United States drop an atomic bomb on Hiroshima in 1945?" '
        "names neither the topic nor an accepted term"
    )
    _assert_named(failures, REVOLUTION)


def test_the_topic_itself_counts_without_being_listed(script):
    topic = QuizTopic("The Civil War", accepted_terms=("Confederacy",))
    quiz = _quiz(
        "Which battle turned the Civil War?", ["Gettysburg", "Antietam", "Shiloh", "Bull Run"]
    )

    assert check_quiz(topic, quiz, script) == []


def test_an_accepted_term_in_an_option_is_enough(script):
    quiz = _quiz("Which battle came first?", ["Lexington", "Yorktown", "Gettysburg", "Antietam"])

    assert check_quiz(script.quiz_topic(REVOLUTION), quiz, script) == []


@pytest.mark.parametrize(
    ("response", "detail"),
    [
        ({"questions": []}, "Quiz response returned no questions"),
        ({}, "Quiz response returned no questions"),
        (
            {"questions": [{"text": "Which act came first?", "options": []}]},
            "question 1: Quiz question is missing text or options",
        ),
    ],
)
def test_the_quiz_shape_checks_stay(script, response, detail):
    failures = check_quiz(script.quiz_topic(REVOLUTION), response, script)

    assert [(failure.rule, failure.detail) for failure in failures] == [(RULE_SHAPE, detail)]
    _assert_named(failures, REVOLUTION)


# ---------------------------------------------------------------------------
# The questions file, the demo scripts and the frontend starters
# ---------------------------------------------------------------------------


# A TypeScript string in single or double quotes. Prettier (singleQuote) writes a string that
# contains an apostrophe in double quotes.
_TS_STRING = re.compile(r"""(['"])((?:(?!\1)[^\\]|\\.)*)\1""", re.S)


def _ts_strings(source: str) -> list[str]:
    """The string literals in a piece of TypeScript, unescaped."""
    return [re.sub(r"\\(.)", r"\1", match.group(2)) for match in _TS_STRING.finditer(source)]


def _ts_chat_starters() -> list[str]:
    """`CHAT_EXAMPLES.us_history` in frontend/lib/examples.ts."""
    source = EXAMPLES_TS.read_text(encoding="utf-8")
    block = re.search(r"export const CHAT_EXAMPLES: ExampleLists = \{(.*?)\n\};", source, re.S)
    assert block is not None
    starters = re.search(r"^\s*us_history: \[(.*?)\]", block.group(1), re.S | re.M)
    assert starters is not None
    return _ts_strings(starters.group(1))


def test_the_string_parser_reads_both_quote_styles():
    source = """
    'Why did colonists protest with the Boston Tea Party?',
    "What was the Harlem Renaissance's legacy?",
    'Why was the \\'Gilded Age\\' called that?',
    "What did \\"Manifest Destiny\\" mean?",
    """

    assert _ts_strings(source) == [
        "Why did colonists protest with the Boston Tea Party?",
        "What was the Harlem Renaissance's legacy?",
        "Why was the 'Gilded Age' called that?",
        'What did "Manifest Destiny" mean?',
    ]


def test_the_chat_starters_are_the_frontend_starters(script):
    starters = _ts_chat_starters()

    assert len(starters) == 4
    assert list(script.chat_starters) == starters


def _demo_documents() -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in DEMO_DOCS.glob("*.md")}


def test_every_question_the_demo_scripts_ask_is_in_the_questions_file(script):
    asked = {
        (name, block.strip())
        for name, text in _demo_documents().items()
        for block in re.findall(r"^```text\n(.*?)\n```$", text, re.S | re.M)
        if "\n" not in block.strip() and block.strip().endswith("?")
    }

    assert {question for _, question in asked} == {STAMP_ACT, TEA_PARTY}
    assert {question for _, question in asked} <= {entry.question for entry in script.chat}


def test_every_scripted_question_is_asked_by_a_demo_script(script):
    documents = "\n".join(_demo_documents().values())

    for entry in script.chat:
        assert entry.question in documents, entry.question


def test_every_quiz_topic_the_demo_scripts_use_is_in_the_questions_file(script):
    named = {
        topic
        for text in _demo_documents().values()
        for match in re.finditer(r"(?:Use|quiz for) `([^`]+)`(?: or `([^`]+)`)?", text)
        for topic in match.groups()
        if topic
    }

    assert named == {REVOLUTION, "The Constitution"}
    assert named == {entry.topic for entry in script.quiz}


@pytest.mark.parametrize(
    "document",
    ["README.md", "CLIENT_DEMO_30MIN.md", "DEMO_PLAYBOOK.md", "DEMO_5MIN.md", "DEMO_PLAN.md"],
)
def test_the_demo_documents_point_to_the_questions_file(document):
    text = (DEMO_DOCS / document).read_text(encoding="utf-8")

    assert "(scripted_questions.yaml)" in text


def test_the_tracked_failure_is_not_a_scripted_question():
    assert REVOLUTION_CAUSES not in QUESTIONS_FILE.read_text(encoding="utf-8")


FOLLOW_UP = re.compile(r"\bfollow[- ]?ups?\b", re.IGNORECASE)
BLANK_LINE = re.compile(r"\n[ \t]*\n")


def _around_chat_questions(text: str) -> str:
    """
    The blocks of `text` (split at blank lines) that hold a scripted chat question, each with
    the block before and the block after it: the line that introduces a ```text question, the
    question, and what the script says next. Empty when `text` quotes no scripted question.
    """
    blocks = [" ".join(block.split()) for block in BLANK_LINE.split(text)]
    hits = [i for i, block in enumerate(blocks) if STAMP_ACT in block or TEA_PARTY in block]
    kept = sorted({j for i in hits for j in (i - 1, i, i + 1) if 0 <= j < len(blocks)})
    return "\n\n".join(blocks[j] for j in kept)


def _chat_scripts() -> dict[str, str]:
    """
    The passages around the scripted chat questions in the demo documents and the questions
    file, by file name. A file that quotes no scripted question is left out.
    """
    passages = {
        path.name: _around_chat_questions(path.read_text(encoding="utf-8"))
        for path in [*sorted(DEMO_DOCS.glob("*.md")), QUESTIONS_FILE]
    }
    return {name: passage for name, passage in passages.items() if passage}


def test_the_chat_scripts_call_no_question_a_follow_up():
    """
    #356: the chat answers each question on its own; earlier messages are not sent.

    The scripts called the Tea Party question "a follow-up", which invites a presenter to ask
    one that leans on the earlier answer, and the tutor answers it without that answer. They
    call it a second question from the same chapter.

    The rule reads only the passages around the scripted questions, so "follow-up" in another
    sense elsewhere in a document (CLIENT_LEAVE_BEHIND.md's follow-up conversation with the
    client) does not break it.
    """
    scripts = _chat_scripts()

    assert {"CLIENT_DEMO_30MIN.md", "DEMO_PLAYBOOK.md", QUESTIONS_FILE.name} <= set(scripts)
    assert [name for name, passage in scripts.items() if FOLLOW_UP.search(passage)] == []


def test_the_follow_up_rule_reads_the_blocks_next_to_a_question():
    """The scope of the rule above: the question's block and its neighbours, nothing further."""
    blocks = [
        "A follow-up conversation would pick one content slice.",
        "Ask:",
        f"```text\n{TEA_PARTY}\n```",
        "Show the sources.",
        "Book a follow-up call.",
    ]

    assert not FOLLOW_UP.search(_around_chat_questions("\n\n".join(blocks)))
    for neighbour in (1, 3):
        changed = [*blocks]
        changed[neighbour] = "A follow-up from the same chapter:"
        assert FOLLOW_UP.search(_around_chat_questions("\n\n".join(changed)))


def test_the_gate_runs_the_content_check():
    gate = GATE.read_text(encoding="utf-8")

    assert 'poetry run python scripts/demo_content_check.py --api-url "$API_URL"' in gate
    # Exit status 2 is an unreadable questions file, not a broken rule: the message says neither
    assert '|| fail "The scripted demo content check failed (see above;' in gate


# ---------------------------------------------------------------------------
# Loading the questions file
# ---------------------------------------------------------------------------


def _raw_script() -> dict[str, Any]:
    import yaml

    data: dict[str, Any] = yaml.safe_load(QUESTIONS_FILE.read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda data: data["chat"][0].update({"expected-terms": {}}), "unknown keys"),
        (lambda data: data["chat"][0].update({"expected_terms": {}}), "needs all_of or any_of"),
        (lambda data: data["chat"][0]["expected_terms"].update({"any": ["x"]}), "unknown keys"),
        (lambda data: data["quiz"][0].update({"accepted_terms": []}), "must not be empty"),
        (lambda data: data.update({"refusal_phrases": ["ok", ""]}), "non-empty strings"),
        (lambda data: data.update({"version": 2}), "version must be 1"),
        (lambda data: data.update({"chat": []}), "chat must be a non-empty list"),
    ],
)
def test_a_malformed_questions_file_is_rejected(change, message):
    data = _raw_script()
    change(data)

    with pytest.raises(ValueError, match=message):
        parse_script(data)


def test_an_unreadable_questions_file_exits_2(tmp_path, capsys):
    path = tmp_path / "questions.yaml"
    path.write_text("version: 2\n", encoding="utf-8")

    assert dcc.main(["--questions", str(path)]) == 2
    assert "version must be 1" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Asking the API (an in-process transport: no server, no network)
# ---------------------------------------------------------------------------


def _fake_api(
    script: dcc.DemoScript,
    answers: dict[str, dict[str, Any]],
    quizzes: dict[str, dict[str, Any]],
    requests: list[httpx.Request],
    status: int = 200,
) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if status != 200:
            return httpx.Response(status, json={"detail": "unavailable"})
        if request.url.path == dcc.ASK_PATH:
            return httpx.Response(200, json=answers[json.loads(request.content)["question"]])
        assert request.url.path == dcc.QUIZ_PATH
        return httpx.Response(200, json=quizzes[request.url.params["topic"]])

    return httpx.MockTransport(handle)


def _good_answers(script: dcc.DemoScript) -> dict[str, dict[str, Any]]:
    tea_party = _recorded(TEA_PARTY_REPORTS[0], "us_history_boston_tea_party")
    starter = {"answer": "An answer from the book [1].", "sources": tea_party["sources"]}
    answers = {question: dict(starter) for question in script.chat_starters}
    answers[STAMP_ACT] = _stamp_act_answer()
    answers[TEA_PARTY] = tea_party
    return answers


def _good_quizzes() -> dict[str, dict[str, Any]]:
    return {
        REVOLUTION: _quiz("Which act taxed printed paper in 1765?", ON_TOPIC_OPTIONS),
        "The Constitution": _quiz(
            "What did the Bill of Rights add to the Constitution?",
            ["Ten amendments", "A president", "A king", "A navy"],
        ),
    }


def test_the_check_asks_each_question_once_and_passes(script, capsys, monkeypatch):
    monkeypatch.setenv("API_KEY", "a-demo-key")
    requests: list[httpx.Request] = []
    transport = _fake_api(script, _good_answers(script), _good_quizzes(), requests)

    assert dcc.main(["--api-url", "http://127.0.0.1:8000/"], transport=transport) == 0

    asks = [json.loads(request.content) for request in requests if request.url.path == dcc.ASK_PATH]
    asked = [body["question"] for body in asks]
    # The Tea Party question is a scripted question and a starter: asked once
    assert asked == [
        STAMP_ACT,
        TEA_PARTY,
        "Why was the Spanish-American War significant for U.S. foreign policy?",
        "What was the Harlem Renaissance and why was it important?",
        "What did Manifest Destiny mean and how did it shape westward expansion?",
    ]
    assert asks[0] == {
        "question": STAMP_ACT,
        "subject": "us_history",
        "top_k": 5,
        "use_kg_expansion": True,
    }
    quizzes = [request for request in requests if request.url.path == dcc.QUIZ_PATH]
    assert [dict(request.url.params) for request in quizzes] == [
        {"topic": REVOLUTION, "num_questions": "1", "subject": "us_history"},
        {"topic": "The Constitution", "num_questions": "1", "subject": "us_history"},
    ]
    assert all(request.headers["X-API-Key"] == "a-demo-key" for request in requests)
    assert all(str(request.url).startswith("http://127.0.0.1:8000/api/v1/") for request in requests)
    out = capsys.readouterr().out
    assert f'OK: chat question "{TEA_PARTY}"' in out
    assert 'OK: chat starter "What was the Harlem Renaissance and why was it important?"' in out
    assert f'OK: quiz topic "{REVOLUTION}"' in out


def test_the_check_fails_on_the_recorded_answers_and_names_each(script, capsys, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    answers = _good_answers(script)
    answers["What was the Harlem Renaissance and why was it important?"] = _issue_361_answer()
    quizzes = {**_good_quizzes(), REVOLUTION: _issue_361_quiz()}
    requests: list[httpx.Request] = []
    transport = _fake_api(script, answers, quizzes, requests)

    assert dcc.main(["--api-url", "http://127.0.0.1:8000"], transport=transport) == 1

    captured = capsys.readouterr()
    assert all("X-API-Key" not in request.headers for request in requests)
    failures = [line for line in captured.out.splitlines() if line.startswith("FAIL: ")]
    assert failures == [
        'FAIL: chat starter "What was the Harlem Renaissance and why was it important?" broke '
        'the "refusal" rule: the answer says "doesn\'t contain enough information": "**The '
        "provided context doesn't contain enough information to explain what caused the "
        'American Revolution.** The text ..."',
        f'FAIL: quiz topic "{REVOLUTION}" broke the "unseen text" rule: question 1 '
        f'"{ISSUE_361_QUIZ_QUESTION}" refers to a text the student never sees: its question '
        'says "the text": "According to the text, how did the effects of the French Revolution '
        'on slavery di..."',
    ]
    assert "2 content rule failure(s)" in captured.err


def test_a_failed_request_names_the_question(script, capsys):
    requests: list[httpx.Request] = []
    sleeps: list[float] = []
    transport = _fake_api(script, {}, {}, requests, status=503)

    assert (
        dcc.main(["--api-url", "http://127.0.0.1:8000"], transport=transport, sleep=sleeps.append)
        == 1
    )

    out = capsys.readouterr().out
    assert (
        f'FAIL: chat question "{STAMP_ACT}" broke the "{RULE_REQUEST}" rule: POST /api/v1/ask '
        "returned HTTP 503\n"
    ) in out
    assert f'FAIL: quiz topic "{REVOLUTION}" broke the "{RULE_REQUEST}" rule' in out
    # Only HTTP 429 is retried
    assert len(requests) == 7
    assert sleeps == []


def _too_many_requests(
    headers: dict[str, str] | None = None, retry_after: str = ""
) -> httpx.Response:
    body = {"detail": "Rate limit exceeded"} | ({"retry_after": retry_after} if retry_after else {})
    return httpx.Response(429, json=body, headers=headers)


def test_a_rate_limited_request_waits_for_retry_after_and_is_sent_again(
    script, capsys, monkeypatch
):
    """`make demo-eval` may have used part of the /ask window just before the gate runs."""
    monkeypatch.delenv("API_KEY", raising=False)
    requests: list[httpx.Request] = []
    sleeps: list[float] = []
    good = _fake_api(script, _good_answers(script), _good_quizzes(), requests)

    def handle(request: httpx.Request) -> httpx.Response:
        if not requests:
            requests.append(request)
            return _too_many_requests({"Retry-After": "7"}, "1 minute")
        return good.handle_request(request)

    transport = httpx.MockTransport(handle)

    assert (
        dcc.main(["--api-url", "http://127.0.0.1:8000"], transport=transport, sleep=sleeps.append)
        == 0
    )

    assert sleeps == [7.0]
    asked = [json.loads(request.content)["question"] for request in requests[:3]]
    assert asked == [STAMP_ACT, STAMP_ACT, TEA_PARTY]
    out = capsys.readouterr().out
    assert (
        f'WAIT: chat question "{STAMP_ACT}" was rate limited (HTTP 429); retry 1/2 in 7s\n'
        f'OK: chat question "{STAMP_ACT}"\n'
    ) in out


@pytest.mark.parametrize(
    ("response", "wait"),
    [
        (_too_many_requests({"Retry-After": "7"}), 7.0),
        (_too_many_requests({"Retry-After": "300"}), dcc.MAX_RETRY_WAIT_SECONDS),
        (_too_many_requests(retry_after="1 minute"), 60.0),
        (_too_many_requests(), dcc.MAX_RETRY_WAIT_SECONDS),
    ],
)
def test_the_wait_follows_retry_after_up_to_a_cap(response, wait):
    """Retry-After, else the API's `retry_after` window, at most 65 seconds."""
    sleeps: list[float] = []
    responses = iter([response, httpx.Response(200, json={"answer": "An answer [1]."})])
    transport = httpx.MockTransport(lambda request: next(responses))

    with httpx.Client(base_url="http://127.0.0.1:8000", transport=transport) as client:
        body = dcc._request(
            client, "item", "POST", dcc.ASK_PATH, report=lambda line: None, sleep=sleeps.append
        )

    assert body == {"answer": "An answer [1]."}
    assert sleeps == [wait]
    assert dcc.MAX_RETRY_WAIT_SECONDS == 65.0


def test_a_request_still_rate_limited_after_two_retries_fails(script, capsys):
    requests: list[httpx.Request] = []
    sleeps: list[float] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _too_many_requests({"Retry-After": "60"}, "1 minute")

    transport = httpx.MockTransport(handle)

    assert (
        dcc.main(["--api-url", "http://127.0.0.1:8000"], transport=transport, sleep=sleeps.append)
        == 1
    )

    # Seven items (five questions, two quiz topics), each sent three times
    assert len(requests) == 21
    assert sleeps == [60.0] * 14
    out = capsys.readouterr().out
    assert (
        f'FAIL: chat question "{STAMP_ACT}" broke the "{RULE_REQUEST}" rule: POST /api/v1/ask '
        "returned HTTP 429 after 2 retries (rate limited: wait a minute, then run the check "
        "again)"
    ) in out
    assert f'FAIL: quiz topic "{REVOLUTION}" broke the "{RULE_REQUEST}" rule' in out
