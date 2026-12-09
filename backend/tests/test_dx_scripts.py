"""
Unit tests for the developer-experience scripts (no services needed).
"""

import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from scripts import build_chunk_windows, evaluate_rag, stack_check

# ---------------------------------------------------------------------------
# ingest_books: bounded downloads and transient-failure retries
# ---------------------------------------------------------------------------


def _chapter_response(status=200):
    import requests

    response = requests.Response()
    response.status_code = status
    response.url = "https://example.com/chapter.md"
    response._content = b"synthetic chapter"
    return response


def test_fetch_text_sets_timeout_and_user_agent(mocker):
    from scripts import ingest_books

    get = mocker.patch.object(ingest_books.requests, "get", return_value=_chapter_response())
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") == "synthetic chapter"
    assert get.call_args.kwargs["timeout"] == 30
    assert "adaptive-knowledge-graph" in get.call_args.kwargs["headers"]["User-Agent"]
    sleep.assert_not_called()


@pytest.mark.parametrize("status", [429, 500, 503, 599])
def test_fetch_text_retries_transient_http_failures(mocker, status):
    from scripts import ingest_books

    get = mocker.patch.object(
        ingest_books.requests, "get", side_effect=[_chapter_response(status), _chapter_response()]
    )
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") == "synthetic chapter"
    assert get.call_count == 2
    sleep.assert_called_once_with(1)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_fetch_text_does_not_retry_permanent_http_failures(mocker, status):
    from scripts import ingest_books

    get = mocker.patch.object(ingest_books.requests, "get", return_value=_chapter_response(status))
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") is None
    get.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("error_name", ["Timeout", "ConnectionError"])
def test_fetch_text_retries_transient_network_failures(mocker, error_name):
    from scripts import ingest_books

    error = getattr(ingest_books.requests, error_name)("synthetic failure")
    get = mocker.patch.object(
        ingest_books.requests, "get", side_effect=[error, _chapter_response()]
    )
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") == "synthetic chapter"
    assert get.call_count == 2
    sleep.assert_called_once_with(1)


def test_fetch_text_stops_after_three_attempts(mocker):
    from scripts import ingest_books

    get = mocker.patch.object(ingest_books.requests, "get", return_value=_chapter_response(503))
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") is None
    assert get.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(1,), (2,)]
    assert all(call.kwargs["timeout"] == 30 for call in get.call_args_list)


def test_fetch_text_stops_after_repeated_timeouts(mocker):
    from scripts import ingest_books

    get = mocker.patch.object(
        ingest_books.requests, "get", side_effect=ingest_books.requests.Timeout("synthetic timeout")
    )
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") is None
    assert get.call_count == 3
    assert [call.args for call in sleep.call_args_list] == [(1,), (2,)]


def test_fetch_text_preserves_none_for_unexpected_failure(mocker):
    from scripts import ingest_books

    get = mocker.patch.object(
        ingest_books.requests, "get", side_effect=RuntimeError("synthetic failure")
    )
    sleep = mocker.patch.object(ingest_books.time, "sleep")
    assert ingest_books.fetch_text("https://example.com/chapter.md") is None
    get.assert_called_once()
    sleep.assert_not_called()


# ---------------------------------------------------------------------------
# stack_check: npm engines ranges
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "requirement", "expected"),
    [
        ("3.11.0", ">=3.11,<3.14", True),
        ("3.13.12", ">=3.11,<3.14", True),
        ("3.10.20", ">=3.11,<3.14", False),
        ("3.14.0", ">=3.11,<3.14", False),
        ("3.14.0", ">=3.11,<3.15", True),
        # A patch-level floor, as pyproject.toml has it
        ("3.11.4", ">=3.11.5,<3.14", False),
        ("3.11.5", ">=3.11.5,<3.14", True),
        ("3.11", ">=3.11.5,<3.14", False),
        ("3.11.9", ">=3.12,<3.15", False),
        ("3.12.1", ">=3.12, !=3.12.1, <3.15", False),
        ("3.12.0", ">3.12,<=3.13", False),
        ("3.13.0", ">3.12,<=3.13", True),
        ("3.12.1", "==3.12.1", True),
    ],
)
def test_python_version_satisfies_declared_range(version, requirement, expected):
    assert stack_check.satisfies_python(version, requirement) is expected


def test_repository_python_floor_is_3_11_5(capsys):
    """The fixed soupsieve releases need Python 3.11.5, so the project does too.

    With a lower floor Poetry locks a second, vulnerable soupsieve for the older interpreters
    (GHSA-6655-6qjp-jx7x, GHSA-7g44-g9rc-x53w, GHSA-mmhr-3c5m-f64f).
    """
    assert stack_check.main(["python-range"]) == 0
    requirement = capsys.readouterr().out.strip()

    assert stack_check.satisfies_python("3.11.4", requirement) is False
    assert stack_check.satisfies_python("3.11.5", requirement) is True
    assert stack_check.satisfies_python("3.13.12", requirement) is True


def test_python_range_reads_pyproject_and_rejects_unsupported_version(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(stack_check, "PROJECT_ROOT", tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry.dependencies]\npython = ">=3.12,<3.15" # changed bounds\n'
    )
    assert stack_check.main(["python-range"]) == 0
    assert capsys.readouterr().out.strip() == ">=3.12,<3.15"
    assert stack_check.main(["python-range", "--version", "3.14.0"]) == 0
    assert stack_check.main(["python-range", "--version", "3.11.9"]) == 1


@pytest.mark.parametrize(
    "contents",
    [
        "[invalid",
        "[tool.poetry.dependencies]\n",
        '[tool.poetry.dependencies]\npython = "^3.11"\n',
        '[tool.poetry.dependencies]\npython = ""\n',
        "[tool.poetry.dependencies]\npython = 3\n",
    ],
)
def test_python_range_reports_bad_metadata_without_traceback(
    tmp_path, monkeypatch, capsys, contents
):
    monkeypatch.setattr(stack_check, "PROJECT_ROOT", tmp_path)
    (tmp_path / "pyproject.toml").write_text(contents)
    assert stack_check.main(["python-range"]) == 1
    output = capsys.readouterr().out
    assert "Cannot read the Python requirement" in output
    assert "Traceback" not in output


def test_python_range_rejects_invalid_later_clause():
    with pytest.raises(ValueError, match="unsupported clause"):
        stack_check.satisfies_python("3.10.0", ">=3.11,not-a-comparison")


def test_python_range_reports_missing_metadata(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(stack_check, "PROJECT_ROOT", tmp_path)
    assert stack_check.main(["python-range"]) == 1
    assert "Cannot read the Python requirement" in capsys.readouterr().out


def _doctor_tools(tmp_path, requirement, installed_version, *, poetry_ready=False):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("lib.sh", "stack_check.py"):
        (scripts / name).write_text(Path("scripts", name).read_text())
    tools = Path("scripts/doctor.sh").read_text().split('section "Resources"')[0]
    (scripts / "doctor-tools.sh").write_text(tools)
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.poetry.dependencies]\npython = "{requirement}"\n'
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("dirname", "grep", "sort", "head"):
        (bin_dir / name).symlink_to(shutil.which(name))
    # Simulate version reporting, while running the actual stdlib metadata reader.
    versioned_name = f"python{installed_version.rsplit('.', 1)[0]}"
    for name, version in (("python3", "3.10.20"), (versioned_name, installed_version)):
        executable = bin_dir / name
        executable.write_text(
            f'#!/bin/bash\nif [ "$1" = -c ]; then echo {shlex.quote(version)}; '
            f'else exec {shlex.quote(sys.executable)} "$@"; fi\n'
        )
        executable.chmod(0o755)
    if poetry_ready:
        poetry = bin_dir / "poetry"
        poetry.write_text("#!/bin/bash\nexit 0\n")
        poetry.chmod(0o755)
    result = subprocess.run(
        [shutil.which("bash"), str(scripts / "doctor-tools.sh")],
        cwd=tmp_path,
        env=_clean_env(PATH=str(bin_dir), SKIP_FRONTEND="1"),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize(
    ("requirement", "version", "supported"),
    [
        (">=3.11,<3.14", "3.13.12", True),
        (">=3.11,<3.14", "3.14.0", False),
        (">=3.14,<3.15", "3.14.0", True),
        (">=3.15,<3.16", "3.14.0", False),
    ],
)
def test_doctor_python_check_follows_changed_bounds(tmp_path, requirement, version, supported):
    output = _doctor_tools(tmp_path, requirement, version)
    if supported:
        executable = f"python{version.rsplit('.', 1)[0]}"
        assert (
            f"Python for the backend: {executable} ({version}) (requires {requirement})" in output
        )
    else:
        assert f"No Python satisfying {requirement} on PATH" in output
        assert "Python for the backend:" not in output


def test_doctor_preserves_existing_environment_warning(tmp_path):
    output = _doctor_tools(tmp_path, ">=3.11,<3.14", "3.14.0", poetry_ready=True)
    assert "No Python satisfying >=3.11,<3.14 on PATH (the existing Poetry environment" in output
    assert "Poetry needs one for the backend" not in output


def test_doctor_rejects_unreadable_requirement_even_with_existing_environment(tmp_path):
    output = _doctor_tools(tmp_path, "^3.11", "3.14.0", poetry_ready=True)
    assert "Cannot determine the backend Python range from pyproject.toml" in output
    assert "unsupported clause" in output
    assert "Python for the backend:" not in output


@pytest.mark.parametrize(
    ("version", "version_range", "expected"),
    [
        ("v20.18.0", ">=20 <21", True),
        ("v26.3.0", ">=20 <21", False),
        ("v22.12.0", "^22.13.0 || >=24", False),
        ("v22.13.0", "^22.13.0 || >=24", True),
        ("v23.1.0", "^22.13.0 || >=24", False),
        ("v24.0.0", "^22.13.0 || >=24", True),
        ("v26.3.0", "^22.13.0 || >=24", True),
        ("v22.0.0", ">=22", True),
        ("v21.9.9", ">=22", False),
        ("v20.1.0", "20.x", True),
        ("v20.2.0", "~20.1", False),
        ("v18.0.0", "*", True),
        ("v18.9.0", ">18", False),
        ("v18.9.0", "<=18", True),
    ],
)
def test_satisfies_npm_ranges(version, version_range, expected):
    assert stack_check.satisfies(version, version_range) is expected


def _fake_node(monkeypatch, version: str | None) -> None:
    """`node --version` prints `version` for stack_check; None means Node is not installed."""

    def run(cmd, **kwargs):
        if version is None:
            raise FileNotFoundError(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{version}\n", stderr="")

    fake = SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
    monkeypatch.setattr(stack_check, "subprocess", fake)


@pytest.mark.parametrize("version", ["v20.18.0", None])
def test_node_check_names_the_command_for_each_version_manager(monkeypatch, capsys, version):
    _fake_node(monkeypatch, version)
    major = (stack_check.PROJECT_ROOT / ".node-version").read_text().strip()

    assert stack_check.main(["node"]) == 1

    output = capsys.readouterr().out
    assert f"Get Node {major} from the repository root" in output
    for command in (
        "`fnm use --install-if-missing` (reads .node-version)",
        "`nvm install` (reads .nvmrc)",
        f"`volta install node@{major}`",
        "https://nodejs.org",
        "SKIP_FRONTEND=1",
    ):
        assert command in output


def test_node_check_passes_on_the_pinned_major(monkeypatch, capsys):
    major = (stack_check.PROJECT_ROOT / ".node-version").read_text().strip()
    _fake_node(monkeypatch, f"v{major}.11.0")

    assert stack_check.main(["node"]) == 0
    assert "satisfies engines.node" in capsys.readouterr().out


def test_node_hint_without_a_readable_node_version(tmp_path, monkeypatch):
    monkeypatch.setattr(stack_check, "PROJECT_ROOT", tmp_path)

    hint = " ".join(stack_check._node_switch_hint("x"))

    assert "Get the Node version in .node-version" in hint
    assert "`volta install node@<version>`" in hint


def test_nvmrc_pins_the_same_node_as_node_version():
    """nvm reads .nvmrc; fnm, the hint and CI read .node-version: they must agree."""
    root = stack_check.PROJECT_ROOT
    assert (root / ".nvmrc").read_text().strip() == (root / ".node-version").read_text().strip()


def test_ollama_check_can_be_skipped(monkeypatch, capsys):
    monkeypatch.setenv("SKIP_OLLAMA_CHECK", "1")
    assert stack_check.main(["ollama"]) == 0
    assert "skipped" in capsys.readouterr().out


def test_ollama_check_reports_unreachable_server(monkeypatch, capsys):
    monkeypatch.delenv("SKIP_OLLAMA_CHECK", raising=False)
    monkeypatch.setattr(
        stack_check,
        "_llm_config",
        lambda: stack_check.LLMConfig("local", "http://127.0.0.1:9", "model:tag"),
    )
    assert stack_check.main(["ollama"]) == 1
    output = capsys.readouterr().out
    assert "not reachable" in output
    assert "SKIP_OLLAMA_CHECK=1" in output


def test_ollama_check_reports_generation_failure(monkeypatch, capsys):
    monkeypatch.delenv("SKIP_OLLAMA_CHECK", raising=False)
    monkeypatch.setattr(
        stack_check,
        "_llm_config",
        lambda: stack_check.LLMConfig("local", "http://ollama:11434", "llama3.1:8b"),
    )

    def fake_http_json(url, payload=None, **kwargs):
        if url.endswith("/api/tags"):
            return 200, {"models": [{"name": "llama3.1:8b"}]}
        assert payload["options"] == {"num_predict": 1}
        return 500, {"error": "llama-server binary not found"}

    monkeypatch.setattr(stack_check, "_http_json", fake_http_json)
    assert stack_check.main(["ollama"]) == 1
    output = capsys.readouterr().out
    assert "cannot generate" in output
    assert "llama-server binary not found" in output
    assert "Reinstall" in output


def test_ollama_check_passes_when_a_token_is_generated(monkeypatch, capsys):
    monkeypatch.delenv("SKIP_OLLAMA_CHECK", raising=False)
    monkeypatch.setattr(
        stack_check,
        "_llm_config",
        lambda: stack_check.LLMConfig("local", "http://ollama:11434", "llama3.1:8b"),
    )
    monkeypatch.setattr(
        stack_check,
        "_http_json",
        lambda url, payload=None, **kwargs: (
            (200, {"models": [{"name": "llama3.1:8b"}]})
            if payload is None
            else (200, {"response": "OK", "done": True})
        ),
    )
    assert stack_check.main(["ollama"]) == 0
    assert "Ollama OK" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# evaluate_rag: pacing, 429 handling, case selection, report
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rate_limit", "interval"),
    [
        ("10/minute", 6.0),
        ("10 per minute", 6.0),
        ("100/hour", 36.0),
        ("5/second", 0.2),
        ("10/2 minutes", 12.0),
        ("10/minute;100/hour", 36.0),
    ],
)
def test_min_interval(rate_limit, interval):
    assert evaluate_rag._min_interval(rate_limit) == pytest.approx(interval)


def test_default_delay_follows_the_ask_rate_limit(monkeypatch):
    from backend.app.core.settings import settings

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_ask", "10/minute")
    # 10/minute -> one request every 6 s plus a small margin: 114 requests never hit a 429
    assert 6.0 < evaluate_rag._default_delay() <= 7.0
    monkeypatch.setattr(settings, "rate_limit_ask", "not a limit")
    assert 6.0 < evaluate_rag._default_delay() <= 7.0
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    assert evaluate_rag._default_delay() == 0.0


def test_pacer_spaces_request_starts():
    now = [100.0]
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    pacer = evaluate_rag.Pacer(6.0, sleep=sleep, clock=lambda: now[0])
    pacer.wait()  # first request: no wait
    now[0] += 2.0  # request took 2 s
    pacer.wait()
    now[0] += 9.0  # slow request: already past the interval
    pacer.wait()
    assert sleeps == [pytest.approx(4.0)]


def test_retry_after_header_and_body():
    assert evaluate_rag._retry_after_seconds(httpx.Response(429, headers={"Retry-After": "7"})) == 7
    body = httpx.Response(429, json={"detail": "Rate limit exceeded", "retry_after": "1 minute"})
    assert evaluate_rag._retry_after_seconds(body) == 60
    assert evaluate_rag._retry_after_seconds(httpx.Response(429, text="busy")) is None


def test_post_ask_retries_429_then_succeeds():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(429, headers={"Retry-After": "2"}, json={})
        return httpx.Response(200, json={"answer": "ok"})

    waits: list[float] = []
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response, _, retries = evaluate_rag._post_ask(
            client,
            "http://api/api/v1/ask",
            {"question": "q"},
            evaluate_rag.Pacer(0.0),
            max_retries=5,
            sleep=waits.append,
        )
    assert response.status_code == 200
    assert retries == 2
    assert waits == [2.0, 2.0]


def test_post_ask_gives_up_after_max_retries():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429))) as client:
        response, _, retries = evaluate_rag._post_ask(
            client,
            "http://api/api/v1/ask",
            {},
            evaluate_rag.Pacer(1.0),
            max_retries=2,
            sleep=lambda s: None,
        )
    assert response.status_code == 429
    assert retries == 2


def test_select_cases_by_subject_and_limit():
    cases = [{"id": str(i), "subject": "economics" if i % 2 else "us_history"} for i in range(6)]
    assert [c["id"] for c in evaluate_rag._select_cases(cases, ["economics"], 2)] == ["1", "3"]
    assert len(evaluate_rag._select_cases(cases, [], None)) == 6


def test_markdown_report_uses_neutral_headings_and_one_trailing_newline(tmp_path):
    report = {
        "generated_at": "2026-09-30T00:00:00+00:00",
        "api_url": "http://localhost:8000",
        "environment_valid": True,
        "run_config": {"subjects": ["economics"], "limit": 1},
        "summary": {"cases": 1},
        "results": [{"id": "c1", "subject": "economics", "tags": ["core"], "kg": {}, "plain": {}}],
    }
    path = tmp_path / "latest.md"
    evaluate_rag._write_markdown(path, report)
    text = path.read_text()
    assert "Client-Readable" not in text
    assert "## Summary signals" in text
    assert "Partial run" in text
    assert text.endswith("\n") and not text.endswith("\n\n")


# ---------------------------------------------------------------------------
# build_chunk_windows / build_knowledge_graph / seed_student_profile
# ---------------------------------------------------------------------------


def test_find_mentions_uses_word_boundaries():
    chunks = [
        {"id": "m1_0", "text": "Warren Harding won in 1920."},
        {"id": "m1_1", "text": "The war ended; the WAR economy shrank."},
    ]
    mentions = build_chunk_windows.find_mentions(chunks, {"War", "Harding"})
    assert sorted(mentions) == [("m1_0", "Harding"), ("m1_1", "War")]


def test_chunk_nodes_keep_sequential_links_and_embeddings():
    chunks = [
        {"id": "m1_0", "text": "a", "module_id": "m1", "next_chunk_id": "m1_1"},
        {"id": "m1_1", "text": "b", "module_id": "m1", "previous_chunk_id": "m1_0"},
    ]
    nodes = build_chunk_windows.to_chunk_nodes(chunks, {"m1_1": [0.1, 0.2]})
    assert nodes[0].text_embedding is None
    assert nodes[1].text_embedding == [0.1, 0.2]
    assert nodes[1].previous_chunk_id == "m1_0"


def test_load_chunks_matches_the_indexer(tmp_path):
    jsonl = tmp_path / "books_demo.jsonl"
    records = [
        {"module_id": "m1", "section": "s", "text": "First sentence. " * 80},
        {"module_id": "m2", "section": "s", "text": "Second module. " * 10},
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    chunks, first_chunks = build_chunk_windows.load_chunks(jsonl)
    ids = [c["id"] for c in chunks]
    assert len(ids) == len(set(ids))
    assert first_chunks == {"m1": "m1_0", "m2": "m2_0"}
    assert chunks[1]["previous_chunk_id"] == chunks[0]["id"]


def test_build_knowledge_graph_does_not_prompt_without_a_terminal(monkeypatch):
    from scripts import build_knowledge_graph

    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("prompted"))
    assert build_knowledge_graph._should_clear("us_history", clear_flag=False) is False
    assert build_knowledge_graph._should_clear("us_history", clear_flag=True) is True


def test_build_knowledge_graph_writes_the_report_without_neo4j(tmp_path, monkeypatch):
    from backend.app.core.settings import settings
    from backend.tests.test_kg_builder import CORPUS
    from scripts import build_knowledge_graph as bkg

    processed = tmp_path / "processed"
    processed.mkdir()
    (processed / "books_us_history.jsonl").write_text(
        "\n".join(json.dumps(record) for record in CORPUS) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(settings, "data_processed_dir", str(processed))
    monkeypatch.setattr(
        bkg, "get_neo4j_adapter", lambda subject_id: pytest.fail("connected to Neo4j")
    )
    monkeypatch.setattr(
        sys, "argv", ["build_knowledge_graph.py", "--subject", "us_history", "--no-persist"]
    )

    bkg.main()

    report = (processed / "build" / "graph_report_us_history.md").read_text(encoding="utf-8")
    assert report.startswith("# Knowledge graph report: us_history\n")
    assert "Builder options: max_concepts=200" in report
    assert "related_method=npmi, cooccurrence_threshold=2, related_top_k=8" in report
    assert "| Stamp Act |" in report
    assert "| PREREQ | glossary |" in report
    assert (processed / "build" / "knowledge_graph_us_history.json").is_file()


class _TunableBuilder:
    def __init__(
        self,
        max_concepts=200,
        *,
        cooccurrence_threshold=2,
        related_top_k=8,
        prereq_patterns=False,
    ):
        pass


class _PlainBuilder:
    def __init__(self, max_concepts=200):
        pass


def test_builder_options_follow_flags_then_env(monkeypatch):
    from scripts import build_knowledge_graph as bkg

    monkeypatch.setattr(bkg, "KGBuilder", _TunableBuilder)
    monkeypatch.delenv("KG_COOCCURRENCE_THRESHOLD", raising=False)
    monkeypatch.delenv("KG_COOCCURRENCE_THRESHOLD_US_HISTORY", raising=False)
    monkeypatch.delenv("KG_PREREQ_PATTERNS", raising=False)
    monkeypatch.delenv("KG_RELATED_TOP_K", raising=False)
    monkeypatch.delenv("KG_RELATED_TOP_K_US_HISTORY", raising=False)
    assert bkg.builder_options("us_history", None, False) == {}

    monkeypatch.setenv("KG_COOCCURRENCE_THRESHOLD", "4")
    assert bkg.builder_options("economics", None, False) == {"cooccurrence_threshold": 4}
    monkeypatch.setenv("KG_COOCCURRENCE_THRESHOLD_US_HISTORY", "3")
    assert bkg.builder_options("us_history", None, False) == {"cooccurrence_threshold": 3}
    # the flag wins over the environment
    assert bkg.builder_options("us_history", 7, True) == {
        "cooccurrence_threshold": 7,
        "prereq_patterns": True,
    }
    monkeypatch.setenv("KG_RELATED_TOP_K_US_HISTORY", "6")
    assert bkg.builder_options("us_history", None, False) == {
        "cooccurrence_threshold": 3,
        "related_top_k": 6,
    }
    assert bkg.builder_options("us_history", None, False, 4)["related_top_k"] == 4
    monkeypatch.setenv("KG_COOCCURRENCE_THRESHOLD", "many")
    with pytest.raises(SystemExit, match="must be an integer"):
        bkg.builder_options("economics", None, False)


def test_builder_options_skip_what_the_builder_does_not_support(monkeypatch):
    from scripts import build_knowledge_graph as bkg

    monkeypatch.setattr(bkg, "KGBuilder", _PlainBuilder)
    assert bkg.builder_options("us_history", 3, True) == {}


def test_seed_student_profile_writes_sqlite_only(tmp_path, monkeypatch):
    from scripts import seed_student_profile

    json_out = tmp_path / "profiles.json"
    monkeypatch.setattr(sys, "argv", ["seed", "--output", str(json_out)])
    with pytest.raises(SystemExit):
        seed_student_profile.main()
    assert not json_out.exists()

    db = tmp_path / "profiles.sqlite3"
    monkeypatch.setattr(sys, "argv", ["seed", "--output", str(db)])
    seed_student_profile.main()
    assert db.exists()


def test_seeded_strong_areas_are_mastered_under_the_band_rule():
    """The seeded learner's concepts at 0.7 or more carry the evidence mastered-v1 asks for.

    The server bands a concept "mastered" only after 5 answers with 80% of them right
    (#350), so a strong area seeded with 7 of 9 would show as in progress.
    """
    from backend.app.student.models import ConceptMastery
    from scripts import seed_student_profile

    (profile,) = seed_student_profile.create_demo_profile("default").values()
    rows = profile["mastery_map"]

    bands = {name: ConceptMastery(**row).mastery_band for name, row in rows.items()}
    mastered = {name for name, band in bands.items() if band == "mastered"}
    strong = {name for name, row in rows.items() if row["mastery_level"] >= 0.7}
    assert mastered == strong
    assert len(strong) == 5


# ---------------------------------------------------------------------------
# scripts/lib.sh and the Makefile read host ports from the repository .env
# ---------------------------------------------------------------------------

DOTENV_FIXTURE = (
    "# host ports only in .env\n"
    "NEO4J_BOLT_PORT=17687\n"
    'API_PORT="18000"\n'
    "export OPENSEARCH_PORT=19200   # inline comment\n"
    "FRONTEND_PORT='13000'\r\n"
    "NEO4J_PASSWORD=not-exported-by-lib\n"
    "API_PORT=18001\n"  # the last assignment wins
)
PROBE = (
    '. scripts/lib.sh && printf "%s|%s|%s|%s|%s|%s" "${NEO4J_URI:-}" "${NEO4J_BOLT_PORT:-}" '
    '"${OPENSEARCH_PORT:-}" "${API_PORT:-}" "${FRONTEND_PORT:-}" "${NEO4J_PASSWORD:-unset}"'
)
PORT_KEYS = ["NEO4J_URI", "NEO4J_BOLT_PORT", "NEO4J_HTTP_PORT", "OPENSEARCH_PORT", "API_PORT"]


def _repo_copy(tmp_path: Path, dotenv: str | None) -> Path:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "lib.sh").write_text(Path("scripts/lib.sh").read_text())
    (tmp_path / "Makefile").write_text(Path("Makefile").read_text())
    if dotenv is not None:
        (tmp_path / ".env").write_text(dotenv)
    return tmp_path


def _clean_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in PORT_KEYS + ["FRONTEND_PORT", "OLLAMA_PORT", "NEO4J_PASSWORD"]
    }
    env.update(extra)
    return env


def test_lib_reads_host_ports_from_dotenv(tmp_path):
    root = _repo_copy(tmp_path, DOTENV_FIXTURE)
    out = subprocess.run(
        ["bash", "-c", PROBE], cwd=root, env=_clean_env(), capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    # NEO4J_URI is derived from the .env bolt port; secrets are never read into the shell
    assert out.stdout == "bolt://localhost:17687|17687|19200|18001|13000|unset"


def test_environment_wins_over_dotenv(tmp_path):
    root = _repo_copy(tmp_path, DOTENV_FIXTURE + "NEO4J_URI=bolt://db.example:7687\n")
    env = _clean_env(API_PORT="28000", OPENSEARCH_PORT="29200")
    out = subprocess.run(["bash", "-c", PROBE], cwd=root, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "bolt://db.example:7687|17687|29200|28000|13000|unset"


def test_lib_without_dotenv_keeps_defaults(tmp_path):
    root = _repo_copy(tmp_path, None)
    out = subprocess.run(
        ["bash", "-c", PROBE], cwd=root, env=_clean_env(), capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout == "|||||unset"


def test_makefile_api_port_follows_dotenv(tmp_path):
    root = _repo_copy(tmp_path, DOTENV_FIXTURE)
    env = _clean_env()
    out = subprocess.run(
        ["make", "-n", "run-api"], cwd=root, env=env, capture_output=True, text=True
    )
    assert "--port 18001" in out.stdout, out.stdout + out.stderr
    env["API_PORT"] = "8123"
    out = subprocess.run(
        ["make", "-n", "run-api"], cwd=root, env=env, capture_output=True, text=True
    )
    assert "--port 8123" in out.stdout


# ---------------------------------------------------------------------------
# lib.sh: what holds a database port when the stack cannot start
# ---------------------------------------------------------------------------

# `docker compose ... ps` lists FAKE_RUNNING, `docker compose ... up` exits FAKE_UP_STATUS,
# `docker ps --filter publish=...` prints FAKE_HOLDER; anything else succeeds silently.
FAKE_DOCKER = """#!/bin/sh
case "$1" in
    compose)
        case " $* " in
            *" up "*) exit "${FAKE_UP_STATUS:-0}" ;;
            *" ps "*) if [ -n "$FAKE_RUNNING" ]; then echo "$FAKE_RUNNING"; fi ;;
        esac
        ;;
    ps) if [ -n "$FAKE_HOLDER" ]; then echo "$FAKE_HOLDER"; fi ;;
esac
exit 0
"""
OLD_OPENSEARCH = "opensearch|opensearchproject/opensearch:2.11.0|compose"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def held_port():
    """A loopback port that something listens on, as another container or process would."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield listener.getsockname()[1]


def _with_fake_docker(tmp_path, opensearch_port, *command, **fake):
    """Run `command` in a copy of the scripts, with a fake docker and free Neo4j ports."""
    root = _repo_copy(tmp_path, None)
    (root / "scripts" / "compose.sh").write_text(Path("scripts/compose.sh").read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    env = _clean_env(
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        NEO4J_HTTP_PORT=str(_free_port()),
        NEO4J_BOLT_PORT=str(_free_port()),
        OPENSEARCH_PORT=str(opensearch_port),
        NO_COLOR="1",
        GIT_SHA="test",
        **{f"FAKE_{key.upper()}": value for key, value in fake.items()},
    )
    return subprocess.run(
        command, cwd=root, env=env, capture_output=True, text=True, timeout=30, check=False
    )


def _report(tmp_path, opensearch_port, **fake):
    return _with_fake_docker(
        tmp_path, opensearch_port, "bash", "-c", ". scripts/lib.sh && report_port_conflicts", **fake
    )


def test_port_conflict_names_the_container_and_how_to_free_it(tmp_path, held_port):
    result = _report(tmp_path, held_port, holder=OLD_OPENSEARCH)

    assert result.returncode == 0, result.stderr
    assert (
        f"Port {held_port} (opensearch) is taken by container opensearch "
        "(opensearchproject/opensearch:2.11.0, compose project compose)"
    ) in result.stderr
    assert "before this stack's compose project became adaptive-kg" in result.stderr
    assert "stop it: docker stop opensearch (its data volumes are kept)" in result.stderr
    assert "OPENSEARCH_PORT=<port> in .env" in result.stderr
    assert "(neo4j)" not in result.stderr  # its ports are free


def test_port_conflict_with_a_process_names_the_lsof_command(tmp_path, held_port):
    result = _report(tmp_path, held_port)

    assert result.returncode == 0, result.stderr
    assert f"Port {held_port} (opensearch) is taken by a process on this machine" in result.stderr
    assert f"lsof -nP -iTCP:{held_port} -sTCP:LISTEN" in result.stderr
    assert "docker stop" not in result.stderr


def test_no_conflict_when_this_stack_holds_the_port(tmp_path, held_port):
    result = _report(tmp_path, held_port, holder=OLD_OPENSEARCH, running="neo4j\nopensearch")

    assert result.returncode == 1
    assert result.stderr == ""


def test_no_conflict_on_free_ports(tmp_path):
    result = _report(tmp_path, _free_port(), holder=OLD_OPENSEARCH)

    assert result.returncode == 1
    assert result.stderr == ""


def test_start_databases_reports_the_conflict_instead_of_the_logs(tmp_path, held_port):
    result = _with_fake_docker(
        tmp_path,
        held_port,
        "bash",
        "-c",
        ". scripts/lib.sh && start_databases",
        holder=OLD_OPENSEARCH,
        up_status="1",
    )

    assert result.returncode == 1
    assert "taken by container opensearch" in result.stderr
    assert "Free the port(s) above" in result.stderr
    assert "logs neo4j opensearch" not in result.stderr


def test_start_databases_points_at_the_logs_without_a_conflict(tmp_path):
    result = _with_fake_docker(
        tmp_path, _free_port(), "bash", "-c", ". scripts/lib.sh && start_databases", up_status="1"
    )

    assert result.returncode == 1
    assert "logs neo4j opensearch" in result.stderr


def test_compose_wrapper_reports_conflicts_only_for_a_failed_up(tmp_path, held_port):
    failed_up = _with_fake_docker(
        tmp_path,
        held_port,
        "bash",
        "scripts/compose.sh",
        "up",
        "-d",
        "neo4j",
        holder=OLD_OPENSEARCH,
        up_status="1",
    )
    assert failed_up.returncode == 1
    assert "taken by container opensearch" in failed_up.stderr

    other = tmp_path / "other"
    other.mkdir()
    logs = _with_fake_docker(other, held_port, "bash", "scripts/compose.sh", "logs", holder="x")
    assert logs.returncode == 0
    assert logs.stderr == ""


def test_every_database_start_goes_through_start_databases():
    for script in ("scripts/quickstart.sh", "scripts/demo_client_prep.sh"):
        code = [
            line
            for line in Path(script).read_text().splitlines()
            if not line.lstrip().startswith("#")
        ]
        assert any(line.strip() == "start_databases" for line in code), script
        assert not [line for line in code if "up -d --wait" in line], script
    lib = Path("scripts/lib.sh").read_text()
    assert lib.count("up -d --wait --wait-timeout") == 1  # only in start_databases
    assert "    start_databases\n" in lib.split("ensure_databases() {")[1]


def test_doctor_names_what_holds_a_database_port(tmp_path, held_port):
    doctor = Path("scripts/doctor.sh").read_text()
    header = doctor.split('section "Tools"')[0]
    ports = doctor.split('section "Ports')[1].split('section "Stack"')[0]
    published = [{"published": str(held_port), "target": 9200}]
    config = json.dumps({"services": {"opensearch": {"ports": published}}})
    root = _repo_copy(tmp_path, None)
    (root / "scripts" / "doctor-ports.sh").write_text(
        header + 'DOCKER_OK=true\nsection "Ports' + ports
    )
    fake_docker = FAKE_DOCKER.replace(
        '            *" ps "*)',
        f'            *" config "*) echo \'{config}\' ;;\n            *" ps "*)',
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(fake_docker)
    (bin_dir / "docker").chmod(0o755)
    result = subprocess.run(
        ["bash", "scripts/doctor-ports.sh"],
        cwd=root,
        env=_clean_env(
            PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            NO_COLOR="1",
            FAKE_HOLDER=OLD_OPENSEARCH,
        ),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert (
        f"{held_port} -> opensearch:9200 is taken by container opensearch "
        "(opensearchproject/opensearch:2.11.0, compose project compose)"
    ) in result.stdout, result.stdout + result.stderr
    assert "stop it: docker stop opensearch" in result.stdout
    assert "OPENSEARCH_PORT=<port> in .env" in result.stdout


def test_legacy_scripts_and_data_are_gone():
    for path in [
        "scripts/ingest_us_history.py",
        "scripts/migrate_to_multisubject.py",
        "scripts/migrate_to_enterprise.py",
        "scripts/fetch_openstax.py",
        "scripts/parse_sections.py",
        "scripts/normalize_book.py",
        "scripts/run_pipeline.sh",
        "scripts/validate_setup.sh",
        "data/processed/knowledge_graph.json",
        "data/processed/knowledge_graph_us_history.json",  # #204: built, not tracked
        "data/processed/knowledge_graph_economics.json",
        "data/processed/books.jsonl",
        "data/processed/student_profiles.json",
    ]:
        assert not Path(path).exists(), path
