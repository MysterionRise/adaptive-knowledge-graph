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

import httpx
import pytest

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
    load_script,
    parse_script,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
QUESTIONS_FILE = REPO_ROOT / "docs" / "demo" / "scripted_questions.yaml"
HISTORY = REPO_ROOT / "docs" / "evals" / "history"
EXAMPLES_TS = REPO_ROOT / "frontend" / "lib" / "examples.ts"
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
    """One arm of a committed evaluation result, as the gate would see it (three sources)."""
    data = json.loads((HISTORY / report).read_text(encoding="utf-8"))
    result = next(result for result in data["results"] if result["id"] == case_id)
    recorded = result[arm]
    return {
        "question": result["question"],
        "answer": recorded["answer"],
        "sources": recorded["sources"][: dcc.CHAT_TOP_K],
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
# sentence can trip the refusal rule. The sources are the KG run's first three in that report,
# where "Further Reading" is third too.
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
        "sources": recorded["sources"],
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
        f'"{britain}", "{britain}"'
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


def _ts_chat_starters() -> list[str]:
    """`CHAT_EXAMPLES.us_history` in frontend/lib/examples.ts."""
    source = EXAMPLES_TS.read_text(encoding="utf-8")
    block = re.search(r"export const CHAT_EXAMPLES: ExampleLists = \{(.*?)\n\};", source, re.S)
    assert block is not None
    starters = re.search(r"^\s*us_history: \[(.*?)\]", block.group(1), re.S | re.M)
    assert starters is not None
    return [
        value.replace("\\'", "'") for value in re.findall(r"'((?:[^'\\]|\\.)*)'", starters.group(1))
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


def test_the_gate_runs_the_content_check():
    gate = GATE.read_text(encoding="utf-8")

    assert 'poetry run python scripts/demo_content_check.py --api-url "$API_URL"' in gate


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
        "top_k": 3,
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
    transport = _fake_api(script, {}, {}, requests, status=429)

    assert dcc.main(["--api-url", "http://127.0.0.1:8000"], transport=transport) == 1

    out = capsys.readouterr().out
    assert (
        f'FAIL: chat question "{STAMP_ACT}" broke the "{RULE_REQUEST}" rule: POST /api/v1/ask '
        "returned HTTP 429 (rate limited: wait a minute, then run the check again)"
    ) in out
    assert f'FAIL: quiz topic "{REVOLUTION}" broke the "{RULE_REQUEST}" rule' in out
    assert len(requests) == 7
