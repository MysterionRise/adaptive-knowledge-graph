"""
The example question that the `/ask` OpenAPI examples and the demo check ask (#340).

"What caused the American Revolution?" got hedged answers: retrieval misses its 1763-1774
passages. Until that is fixed, the examples ask a rehearsal case of the golden set whose expected
section was retrieved in every committed evaluation run, and which got a cited answer in every
committed run that generated answers. The original question stays in the golden set as a tracked
failure.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

from backend.app.api.routes.ask import (
    _SOURCE_PREVIEW_CHARS,
    QuestionRequest,
    QuestionResponse,
    _format_sources,
)
from backend.app.main import app
from backend.app.rag.chunker import chunk_for_rag
from scripts.demo_content_check import ask_payload, load_script

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_SET = REPO_ROOT / "data" / "evals" / "golden_qa.yaml"
US_HISTORY_BOOK = REPO_ROOT / "data" / "processed" / "books_us_history.jsonl"
DEMO_CHECK = REPO_ROOT / "scripts" / "demo_client_check.sh"
DEMO_QUESTIONS = REPO_ROOT / "docs" / "demo" / "scripted_questions.yaml"

TRACKED_FAILURE = "What caused the American Revolution?"
EXAMPLE_CASE = "us_history_boston_tea_party"


def _case(case_id: str) -> dict:
    golden = yaml.safe_load(GOLDEN_SET.read_text(encoding="utf-8"))
    return next(case for case in golden["cases"] if case["id"] == case_id)


def _schema_example(model: str) -> dict:
    example: dict = app.openapi()["components"]["schemas"][model]["examples"][0]
    return example


def _modules() -> dict[str, dict]:
    """The US History book's records by module title (`<chapter> - <section>`)."""
    records = [
        json.loads(line)
        for line in US_HISTORY_BOOK.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return {record["module_title"]: record for record in records}


def test_the_tracked_failure_stays_in_the_golden_set():
    assert _case("us_history_revolution_causes")["question"] == TRACKED_FAILURE


def test_the_example_case_is_a_us_history_rehearsal_case():
    case = _case(EXAMPLE_CASE)
    assert case["subject"] == "us_history"
    assert case["split"] == "rehearsal"


def test_the_request_example_asks_the_golden_question():
    example = _schema_example("QuestionRequest")

    assert example["question"] == _case(EXAMPLE_CASE)["question"]
    assert example["subject"] == "us_history"
    QuestionRequest.model_validate(example)
    paths = app.openapi()["paths"]
    for path in ("/api/v1/ask", "/api/v1/ask/stream", "/api/v1/retrieve"):
        body = paths[path]["post"]["requestBody"]["content"]["application/json"]
        assert body["schema"] == {"$ref": "#/components/schemas/QuestionRequest"}


def test_no_openapi_example_asks_the_tracked_failure():
    assert TRACKED_FAILURE not in json.dumps(app.openapi())


def test_the_response_example_answers_the_request_example():
    example = _schema_example("QuestionResponse")

    response = QuestionResponse.model_validate(example)
    assert response.question == _schema_example("QuestionRequest")["question"]
    cited = {int(number) for number in re.findall(r"\[(\d+)\]", response.answer)}
    assert cited == set(range(1, len(response.sources) + 1))


def test_the_response_example_sources_look_like_the_api_returns_them():
    example = _schema_example("QuestionResponse")
    modules = _modules()
    case = _case(EXAMPLE_CASE)

    for source in example["sources"]:
        record = modules[source["module_title"]]
        assert source["section"] in case["expected_sources"]
        assert record["book_title"] == "US History"
        # The chunk the id names, cut as the indexer cuts the module: the example shows the
        # source the API returns for it, a preview of the chunk's first characters
        chunks, _ = chunk_for_rag([record])
        chunk = next((chunk for chunk in chunks if chunk["id"] == source["id"]), None)
        assert chunk is not None
        assert source["text"] == chunk["text"][:_SOURCE_PREVIEW_CHARS] + "..."
        assert _format_sources([{**chunk, "score": source["score"]}]) == [source]


def test_the_demo_check_asks_the_golden_question():
    """The gate asks the questions in docs/demo/scripted_questions.yaml (#361).

    It asks with top_k 5, as the chat page and the committed evaluation runs do.
    """
    script = load_script(DEMO_QUESTIONS)
    question = _case(EXAMPLE_CASE)["question"]

    assert question in [entry.question for entry in script.chat]
    assert ask_payload(question, script.subject) == {
        "question": question,
        "subject": "us_history",
        "top_k": 5,
        "use_kg_expansion": True,
    }
    assert TRACKED_FAILURE not in DEMO_CHECK.read_text(encoding="utf-8")
    assert TRACKED_FAILURE not in DEMO_QUESTIONS.read_text(encoding="utf-8")
