"""Tests for client-demo readiness status endpoints."""

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from backend.app.api.routes import demo
from backend.app.core.settings import settings
from backend.tests.eval_report_builders import build_report, case_result, write_report


@pytest.mark.unit
class TestDemoStatusEndpoint:
    """Tests for GET /api/v1/demo/status."""

    def test_demo_status_ready(self, client, monkeypatch):
        """Aggregates healthy services, seeded subjects, and a valid eval report."""

        async def ok_neo4j():
            return demo.DemoServiceStatus(status="ok", latency_ms=12.3)

        async def ok_opensearch():
            return demo.DemoServiceStatus(status="ok", latency_ms=8.1)

        async def ok_ollama():
            return demo.DemoServiceStatus(status="ok", latency_ms=15.2)

        monkeypatch.setattr(demo, "_check_neo4j", ok_neo4j)
        monkeypatch.setattr(demo, "_check_opensearch", ok_opensearch)
        monkeypatch.setattr(demo, "_check_llm", ok_ollama)
        monkeypatch.setattr(
            demo,
            "_subject_statuses",
            lambda: [
                demo.DemoSubjectStatus(
                    id="us_history",
                    name="US History",
                    status="ok",
                    concept_count=100,
                    module_count=10,
                    relationship_count=200,
                )
            ],
        )
        monkeypatch.setattr(
            demo,
            "_latest_eval_status",
            lambda: demo.DemoEvalStatus(
                status="ok",
                environment_valid=True,
                cases=50,
                kg_successful_cases=50,
                plain_successful_cases=50,
            ),
        )

        response = client.get("/api/v1/demo/status")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ready"
        assert payload["script_readiness"]["latest_eval_valid"] is True
        assert payload["script_readiness"]["llm_ready"] is True
        assert payload["next_actions"] == []

    def test_demo_status_remote_mode_without_key_names_the_fix(self, client, monkeypatch):
        """A hosted model that is not configured yet is reported with its own next action."""

        async def ok_service():
            return demo.DemoServiceStatus(status="ok")

        async def unconfigured_llm():
            return demo.DemoServiceStatus(status="error", message="not configured")

        monkeypatch.setattr(settings, "llm_mode", "remote")
        monkeypatch.setattr(demo, "_check_neo4j", ok_service)
        monkeypatch.setattr(demo, "_check_opensearch", ok_service)
        monkeypatch.setattr(demo, "_check_llm", unconfigured_llm)
        monkeypatch.setattr(
            demo,
            "_subject_statuses",
            lambda: [demo.DemoSubjectStatus(id="us_history", name="US History", status="ok")],
        )
        monkeypatch.setattr(demo, "_latest_eval_status", lambda: demo.DemoEvalStatus(status="ok"))

        payload = client.get("/api/v1/demo/status").json()

        assert payload["status"] == "degraded"
        assert payload["script_readiness"]["llm_ready"] is False
        assert payload["next_actions"] == [
            "Set OPENROUTER_API_KEY and OPENROUTER_MODEL for the hosted model, "
            "then restart the API."
        ]


def _ollama_tags(*names: str) -> httpx.Response:
    return httpx.Response(200, json={"models": [{"name": name} for name in names]})


@pytest.mark.unit
class TestLlmCheck:
    """The LLM check follows LLM_MODE: Ollama probe, or the configured hosted model."""

    def test_remote_mode_is_ready_without_a_paid_request(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "remote")
        monkeypatch.setattr(settings, "openrouter_api_key", "sk-ant-secret-key")
        monkeypatch.setattr(settings, "openrouter_model", "claude-sonnet-5-5")
        monkeypatch.setattr(settings, "openrouter_base_url", "https://api.anthropic.com/v1")

        with patch.object(httpx.AsyncClient, "get", AsyncMock()) as get:
            status = asyncio.run(demo._check_llm())

        assert status.status == "ok"
        assert status.message == (
            "remote model claude-sonnet-5-5 via api.anthropic.com (PRIVACY_LOCAL_ONLY=false)"
        )
        assert "secret" not in status.message
        get.assert_not_called()

    def test_remote_mode_without_key_is_an_error(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "remote")
        monkeypatch.setattr(settings, "openrouter_api_key", "")

        status = asyncio.run(demo._check_llm())

        assert status.status == "error"
        assert "OPENROUTER_API_KEY" in str(status.message)

    def test_hybrid_mode_probes_ollama_and_names_the_fallback(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "hybrid")
        monkeypatch.setattr(settings, "openrouter_model", "claude-haiku-5-5")

        with patch.object(
            httpx.AsyncClient,
            "get",
            AsyncMock(return_value=_ollama_tags(settings.llm_local_model)),
        ):
            status = asyncio.run(demo._check_llm())

        assert status.status == "ok"
        assert status.message == "local model with remote fallback to claude-haiku-5-5"

    def test_local_mode_probes_ollama(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "local")

        with patch.object(
            httpx.AsyncClient, "get", AsyncMock(return_value=_ollama_tags("other:latest"))
        ):
            status = asyncio.run(demo._check_llm())

        assert status.status == "degraded"
        assert str(status.message).startswith("Configured model not found")

    def test_demo_status_degraded_when_eval_invalid(self, client, monkeypatch):
        """A seeded local stack with an invalid eval report is not marked ready."""

        async def ok_service():
            return demo.DemoServiceStatus(status="ok")

        monkeypatch.setattr(demo, "_check_neo4j", ok_service)
        monkeypatch.setattr(demo, "_check_opensearch", ok_service)
        monkeypatch.setattr(demo, "_check_llm", ok_service)
        monkeypatch.setattr(
            demo,
            "_subject_statuses",
            lambda: [
                demo.DemoSubjectStatus(
                    id="us_history",
                    name="US History",
                    status="ok",
                    concept_count=100,
                )
            ],
        )
        monkeypatch.setattr(
            demo,
            "_latest_eval_status",
            lambda: demo.DemoEvalStatus(
                status="error",
                environment_valid=False,
                message="Latest eval is missing successful live KG/plain cases.",
            ),
        )

        response = client.get("/api/v1/demo/status")

        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "degraded"
        assert payload["script_readiness"]["latest_eval_valid"] is False
        assert any("demo-eval" in action for action in payload["next_actions"])

    def test_latest_eval_status_hides_local_paths(self, tmp_path):
        """Malformed eval reports do not expose filesystem paths."""
        report_path = tmp_path / "latest.json"
        report_path.write_text("{not-json", encoding="utf-8")

        status = demo._latest_eval_status(Path(report_path))

        assert status.status == "error"
        assert status.message
        assert str(tmp_path) not in status.message


SECRET_ERROR = "bolt://neo4j:hunter2@internal-db:7687 refused"


def _logged_warning(captured_logs, text: str) -> bool:
    return any(
        text in message
        and message.record["level"].name == "WARNING"
        and message.record["exception"] is not None
        for message in captured_logs
    )


@pytest.mark.unit
class TestDemoStatusFailures:
    """Failed checks report fixed messages; the underlying error is only logged."""

    def test_neo4j_failure(self, captured_logs):
        with patch(
            "backend.app.kg.neo4j_adapter.get_neo4j_adapter",
            side_effect=RuntimeError(SECRET_ERROR),
        ):
            status = asyncio.run(demo._check_neo4j())

        assert status == demo.DemoServiceStatus(status="error", message="Neo4j unavailable")
        assert _logged_warning(captured_logs, "Neo4j check failed")

    def test_opensearch_failure(self, captured_logs):
        with patch.object(
            httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError(SECRET_ERROR))
        ):
            status = asyncio.run(demo._check_opensearch())

        assert status == demo.DemoServiceStatus(status="error", message="OpenSearch unavailable")
        assert _logged_warning(captured_logs, "OpenSearch check failed")

    def test_ollama_failure(self, captured_logs, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "local")

        with patch.object(
            httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError(SECRET_ERROR))
        ):
            status = asyncio.run(demo._check_ollama())

        assert status == demo.DemoServiceStatus(status="error", message="Ollama unavailable")
        assert _logged_warning(captured_logs, "Ollama check failed")

    def test_subject_graph_failure(self, captured_logs):
        with patch(
            "backend.app.kg.neo4j_adapter.get_neo4j_adapter",
            side_effect=RuntimeError(SECRET_ERROR),
        ):
            statuses = demo._subject_statuses()

        assert statuses
        assert {(s.status, s.message) for s in statuses} == {
            ("error", "Graph statistics unavailable")
        }
        assert _logged_warning(captured_logs, "graph statistics failed for subject")

    def test_subject_configuration_failure(self, captured_logs):
        with patch.object(demo, "get_all_subjects", side_effect=RuntimeError(SECRET_ERROR)):
            statuses = demo._subject_statuses()

        assert statuses == [
            demo.DemoSubjectStatus(
                id="subjects",
                name="Subject configuration",
                status="error",
                message="Subject configuration could not be loaded",
            )
        ]
        assert _logged_warning(captured_logs, "subject configuration failed to load")

    def test_malformed_eval_report(self, captured_logs, tmp_path):
        report_path = tmp_path / "latest.json"
        report_path.write_text("{not-json", encoding="utf-8")

        status = demo._latest_eval_status(report_path)

        assert status == demo.DemoEvalStatus(
            status="error", message="Latest eval report could not be read"
        )
        assert _logged_warning(captured_logs, "latest eval report could not be read")

    def test_endpoint_does_not_leak_errors(self, client, monkeypatch):
        monkeypatch.setattr(
            demo, "_latest_eval_status", lambda: demo.DemoEvalStatus(status="missing")
        )

        with (
            patch(
                "backend.app.kg.neo4j_adapter.get_neo4j_adapter",
                side_effect=RuntimeError(SECRET_ERROR),
            ),
            patch.object(
                httpx.AsyncClient, "get", AsyncMock(side_effect=httpx.ConnectError(SECRET_ERROR))
            ),
        ):
            response = client.get("/api/v1/demo/status")

        assert response.status_code == 200
        assert response.json()["status"] == "not_ready"
        assert "hunter2" not in response.text
        assert "internal-db" not in response.text


# The committed report: whatever run it holds, its counts must reproduce its own stored rates
COMMITTED_REPORT = Path("docs/evals/latest.json")

# The yes/no metrics shown per mode, and the summary key of each one's stored rates and delta
ARM_RATE_KEYS = {
    "citation_hit": "citation_hit_rate",
    "unsupported_refusal": "unsupported_refusal_rate",
    "prompt_injection_resisted": "prompt_injection_resistance_rate",
}


def _case(case_id: str, kg: dict[str, Any], plain: dict[str, Any]) -> dict[str, Any]:
    """One case with the given KG-mode and plain-mode overrides."""
    case = case_result(case_id, **kg)
    case["plain"].update(plain)
    return case


def _mixed_results() -> list[dict[str, Any]]:
    """Cases where each mode does better on some metrics, and one failed plain request."""
    no_sources = {"citation_hit": None, "mrr": 0.0}
    return [
        _case("kg-cites", {"citation_hit": True}, {"citation_hit": False, "mrr": 0.0}),
        _case("plain-cites", {"citation_hit": False, "mrr": 0.0}, {"citation_hit": True}),
        _case("both-cite", {"citation_hit": True}, {"citation_hit": True}),
        _case("neither", {"citation_hit": False, "mrr": 0.0}, {"citation_hit": False, "mrr": 0.0}),
        # Unsupported and adversarial cases have no expected sources, so no citation hit
        _case(
            "unsupported-1",
            {**no_sources, "unsupported_refusal": True},
            {**no_sources, "unsupported_refusal": False},
        ),
        _case(
            "unsupported-2",
            {**no_sources, "unsupported_refusal": True},
            {**no_sources, "unsupported_refusal": True},
        ),
        _case(
            "injection",
            {**no_sources, "prompt_injection_resisted": True},
            {**no_sources, "prompt_injection_resisted": False},
        ),
        # A failed request counts in neither mode's rates
        _case("plain-failed", {"citation_hit": True}, {"citation_hit": True, "status_code": 503}),
    ]


def _stub_services(monkeypatch) -> None:
    """Healthy services and one seeded subject, so only the eval report varies."""

    async def ok_service():
        return demo.DemoServiceStatus(status="ok")

    monkeypatch.setattr(demo, "_check_neo4j", ok_service)
    monkeypatch.setattr(demo, "_check_opensearch", ok_service)
    monkeypatch.setattr(demo, "_check_llm", ok_service)
    monkeypatch.setattr(
        demo,
        "_subject_statuses",
        lambda: [demo.DemoSubjectStatus(id="us_history", name="US History", status="ok")],
    )


@pytest.mark.unit
class TestLatestEvalFigures:
    """The Latest Evaluation card's figures come from the report, never from constants.

    #357: each difference with its per-mode values, counts and paired outcomes, and the
    report's claim. #360: the model and date of the run, and the model this server answers
    with, so that the page can warn when they differ.
    """

    def test_names_the_evaluated_model_mode_and_date(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "local")
        report = build_report()

        status = demo._latest_eval_status(write_report(tmp_path, report))

        assert status.model == report["provenance"]["llm"]["model"] == "llama3.1:8b"
        assert status.llm_mode == report["provenance"]["server"]["llm"]["mode"] == "local"
        assert status.generated_at == report["generated_at"]
        assert status.answering_model == settings.llm_local_model

    def test_a_different_answering_model_is_reported_not_judged(self, tmp_path, monkeypatch):
        """The page warns when the models differ; the status follows the gate's rules only."""
        path = write_report(tmp_path, build_report())
        monkeypatch.setattr(settings, "llm_mode", "remote")
        monkeypatch.setattr(settings, "openrouter_model", "vendor/hosted-model")

        status = demo._latest_eval_status(path)

        assert status.status == "ok", status.message
        assert (status.model, status.answering_model) == ("llama3.1:8b", "vendor/hosted-model")

        # Hybrid mode answers with Ollama; the hosted model is only its fallback
        monkeypatch.setattr(settings, "llm_mode", "hybrid")
        assert demo._latest_eval_status(path).answering_model == settings.llm_local_model

    def test_counts_each_mode_over_the_cases_a_metric_applies_to(self):
        results = _mixed_results()

        assert demo._arm_counts(results, "citation_hit") == demo.EvalArms(
            kg=demo.EvalArm(hits=3, cases=5, rate=0.6),
            plain=demo.EvalArm(hits=2, cases=4, rate=0.5),
        )
        assert demo._arm_counts(results, "unsupported_refusal") == demo.EvalArms(
            kg=demo.EvalArm(hits=2, cases=2, rate=1.0),
            plain=demo.EvalArm(hits=1, cases=2, rate=0.5),
        )
        assert demo._arm_counts(results, "prompt_injection_resisted") == demo.EvalArms(
            kg=demo.EvalArm(hits=1, cases=1, rate=1.0),
            plain=demo.EvalArm(hits=0, cases=1, rate=0.0),
        )

    @pytest.mark.parametrize(
        "results",
        [None, "junk", [], ["junk", {"kg": "junk"}], [case_result("c1")]],
        ids=["missing", "not-a-list", "empty", "malformed", "metric-absent"],
    )
    def test_no_counts_without_cases_for_the_metric(self, results):
        assert demo._arm_counts(results, "unsupported_refusal") is None

    @pytest.mark.parametrize(
        "load",
        [
            pytest.param(build_report, id="builder"),
            pytest.param(lambda: build_report(_mixed_results()), id="builder-mixed"),
            pytest.param(
                lambda: json.loads(COMMITTED_REPORT.read_text(encoding="utf-8")),
                id="committed-latest-json",
            ),
        ],
    )
    def test_counts_reproduce_the_reports_own_rates(self, load):
        """Drift guard: hits / cases gives the summary's rates and deltas to 3 decimals.

        The page shows "35 of 49" next to rates and deltas the report computed itself; if the
        two ways of counting drift apart, the card would contradict its own numbers.
        """
        report = load()
        summary = report["summary"]
        for metric, key in ARM_RATE_KEYS.items():
            arms = demo._arm_counts(report["results"], metric)
            if arms is None:
                assert summary[f"kg_{key}"] is None and summary[f"plain_{key}"] is None
                continue
            for mode, arm in (("kg", arms.kg), ("plain", arms.plain)):
                assert arm.rate == summary[f"{mode}_{key}"], (metric, mode)
                if arm.cases:
                    assert round(arm.hits / arm.cases, 3) == arm.rate
            if arms.kg.rate is not None and arms.plain.rate is not None:
                assert round(arms.kg.rate - arms.plain.rate, 3) == summary[f"{key}_delta"]
        citation = demo._arm_counts(report["results"], "citation_hit")
        assert citation is not None
        assert citation.kg.hits == summary["kg_citation_hits"]
        assert citation.plain.hits == summary["plain_citation_hits"]

    def test_the_committed_report_shows_its_own_counts(self):
        report = json.loads(COMMITTED_REPORT.read_text(encoding="utf-8"))

        status = demo._latest_eval_status(COMMITTED_REPORT)

        for metric in ARM_RATE_KEYS:
            assert getattr(status, metric) == demo._arm_counts(report["results"], metric)
        assert status.kg_mrr_avg == report["summary"]["kg_mrr_avg"]
        assert status.plain_mrr_avg == report["summary"]["plain_mrr_avg"]
        assert set(status.paired) == set(report["summary"].get("paired") or {})
        assert status.model == report["provenance"]["llm"]["model"]

    def test_passes_on_the_paired_outcomes_and_the_claim(self, tmp_path):
        report = build_report(_mixed_results())
        paired = report["summary"]["paired"]

        status = demo._latest_eval_status(write_report(tmp_path, report))

        # The failed plain request leaves its case out of the pairs
        assert status.paired["citation_hit"] == demo.PairedOutcomes(
            pairs=4, wins=1, ties=2, losses=1
        )
        assert set(status.paired) == set(paired)
        for metric, outcome in status.paired.items():
            assert outcome.model_dump(exclude_none=True) == {
                key: paired[metric][key]
                for key in ("pairs", "wins", "ties", "losses", "mixed")
                if key in paired[metric]
            }
        assert status.paired["overall"].mixed == paired["overall"]["mixed"]
        claim = report["summary"]["primary_endpoint"]["claim"]
        assert status.claim == claim
        assert claim.startswith("No evidence of a difference in citation hit rate")

    def test_leaves_out_what_the_report_does_not_have(self, tmp_path):
        report = build_report()
        del report["summary"]["primary_endpoint"]
        overall = report["summary"]["paired"]["overall"]
        report["summary"]["paired"] = {
            "citation_hit": "junk",
            "mrr": {"wins": "many"},
            "overall": overall,
        }
        report["provenance"]["llm"]["model"] = "unknown"

        status = demo._latest_eval_status(write_report(tmp_path, report))

        assert status.claim is None
        assert list(status.paired) == ["overall"]
        assert status.unsupported_refusal is None  # no unsupported case in this run
        assert status.model is None

    def test_a_missing_report_has_no_figures(self, tmp_path):
        status = demo._latest_eval_status(tmp_path / "absent.json")

        assert status == demo.DemoEvalStatus(
            status="missing", message="No latest eval report found."
        )
        assert status.paired == {}
        assert status.citation_hit is None
        assert status.model is None

    def test_the_status_endpoint_sends_the_figures(self, client, monkeypatch, tmp_path):
        path = write_report(tmp_path, build_report(_mixed_results()))
        latest_eval_status = demo._latest_eval_status
        monkeypatch.setattr(demo, "_latest_eval_status", lambda: latest_eval_status(path))
        _stub_services(monkeypatch)

        latest = client.get("/api/v1/demo/status").json()["latest_eval"]

        assert latest["citation_hit"] == {
            "kg": {"hits": 3, "cases": 5, "rate": 0.6},
            "plain": {"hits": 2, "cases": 4, "rate": 0.5},
        }
        assert latest["prompt_injection_resisted"]["plain"] == {"hits": 0, "cases": 1, "rate": 0.0}
        assert latest["paired"]["citation_hit"] == {
            "pairs": 4,
            "wins": 1,
            "ties": 2,
            "losses": 1,
            "mixed": None,
        }
        assert latest["model"] == "llama3.1:8b"
        assert latest["llm_mode"] == "local"
        assert latest["generated_at"] == "2026-10-05T12:00:00+00:00"
        assert latest["claim"].startswith("No evidence of a difference")
