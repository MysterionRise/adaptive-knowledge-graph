"""Tests for client-demo readiness status endpoints."""

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.api.routes import demo
from backend.app.core.rate_limit import limiter
from backend.app.core.settings import Settings, settings
from backend.app.main import create_app
from backend.tests.eval_report_builders import build_report, case_result, write_report
from backend.tests.fake_llm_provider import HOSTED_LLM_HOST, HOSTED_LLM_KEY, HOSTED_LLM_MODEL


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
        """A hosted model that is not configured yet is reported with its own next action.

        The overall status is not_ready (it was degraded before #353): in remote mode the
        hosted model is the only LLM, so, as in /health/ready, an error there is critical.
        """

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

        assert payload["status"] == "not_ready"
        assert payload["script_readiness"]["llm_ready"] is False
        assert payload["next_actions"] == [
            "Set OPENROUTER_API_KEY and OPENROUTER_MODEL for the hosted model, "
            "then restart the API."
        ]


# A hosted-model configuration with values that must never reach a public response
HOSTED_MODEL = "vendor/hosted-model-x"
HOSTED_KEY = "sk-hosted-secret-value"
HOSTED_BASE_URL = "https://user:url-secret@llm.example.test:8443/private/v1"
HOSTED_HOST = "llm.example.test"
OLLAMA_HOST = "http://10.20.30.40:11434"
PRODUCTION_API_KEY = "production-api-key-0123456789"


def _hosted(monkeypatch, mode: str = "remote") -> None:
    monkeypatch.setattr(settings, "llm_mode", mode)
    monkeypatch.setattr(settings, "openrouter_model", HOSTED_MODEL)
    monkeypatch.setattr(settings, "openrouter_api_key", HOSTED_KEY)
    monkeypatch.setattr(settings, "openrouter_base_url", HOSTED_BASE_URL)
    monkeypatch.setattr(settings, "llm_ollama_host", OLLAMA_HOST)


def _assert_no_configuration_leaks(text: str) -> None:
    for secret in (HOSTED_KEY, "url-secret", "user:", "8443", "/private", "10.20.30.40"):
        assert secret not in text


@pytest.mark.unit
class TestDemoPositioning:
    """The Demo Status headline says "local" only when the local model answers (#362)."""

    def test_local_mode_keeps_the_local_headline(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "local")

        assert demo._positioning() == (
            "Controlled local OpenStax client demo; not production certification infrastructure."
        )

    def test_remote_mode_names_the_hosted_llm_and_makes_no_local_claim(self, monkeypatch):
        _hosted(monkeypatch)
        monkeypatch.setattr(settings, "app_env", "development")

        positioning = demo._positioning()

        assert positioning == (
            "Controlled OpenStax client demo using a hosted LLM (llm.example.test); "
            "not production certification infrastructure."
        )
        assert "local" not in positioning.lower()
        _assert_no_configuration_leaks(positioning)

    def test_hybrid_mode_names_the_hosted_fallback(self, monkeypatch):
        _hosted(monkeypatch, mode="hybrid")
        monkeypatch.setattr(settings, "app_env", "development")

        assert demo._positioning() == (
            "Controlled OpenStax client demo using a local LLM with a hosted fallback "
            "(llm.example.test); not production certification infrastructure."
        )

    @pytest.mark.parametrize("mode", ["remote", "hybrid"])
    def test_production_does_not_name_the_provider(self, monkeypatch, mode):
        _hosted(monkeypatch, mode=mode)
        monkeypatch.setattr(settings, "app_env", "production")

        positioning = demo._positioning()

        assert "hosted" in positioning
        assert HOSTED_HOST not in positioning

    def test_remote_mode_headline_on_the_endpoint(self, client, monkeypatch):
        async def ok_service():
            return demo.DemoServiceStatus(status="ok")

        _hosted(monkeypatch)
        monkeypatch.setattr(demo, "_check_neo4j", ok_service)
        monkeypatch.setattr(demo, "_check_opensearch", ok_service)
        monkeypatch.setattr(demo, "_check_llm", ok_service)
        monkeypatch.setattr(demo, "_subject_statuses", lambda: [])
        monkeypatch.setattr(demo, "_latest_eval_status", lambda: demo.DemoEvalStatus(status="ok"))

        positioning = client.get("/api/v1/demo/status").json()["positioning"]

        assert "hosted LLM" in positioning
        assert "local" not in positioning.lower()


@pytest.mark.unit
class TestDeploymentEndpoint:
    """GET /api/v1/demo/deployment: which model answers, for the About page (#362)."""

    def test_local_mode(self, client, monkeypatch):
        monkeypatch.setattr(settings, "llm_mode", "local")
        monkeypatch.setattr(settings, "llm_ollama_host", OLLAMA_HOST)
        monkeypatch.setattr(settings, "openrouter_base_url", HOSTED_BASE_URL)

        response = client.get("/api/v1/demo/deployment")

        assert response.status_code == 200
        assert response.json() == {
            "llm_mode": "local",
            "hosted_llm": False,
            "model": settings.llm_local_model,
            "app_version": settings.app_version,
        }
        # An unused hosted provider is not named
        assert HOSTED_HOST not in response.text
        _assert_no_configuration_leaks(response.text)

    def test_remote_mode_names_the_model_provider_and_version(self, client, monkeypatch):
        _hosted(monkeypatch)

        response = client.get("/api/v1/demo/deployment")

        assert response.status_code == 200
        assert response.json() == {
            "llm_mode": "remote",
            "hosted_llm": True,
            "model": HOSTED_MODEL,
            "provider_host": HOSTED_HOST,
            "app_version": settings.app_version,
        }
        _assert_no_configuration_leaks(response.text)

    def test_hybrid_mode_names_the_local_model_and_the_fallback_provider(self, client, monkeypatch):
        _hosted(monkeypatch, mode="hybrid")

        assert client.get("/api/v1/demo/deployment").json() == {
            "llm_mode": "hybrid",
            "hosted_llm": True,
            "model": settings.llm_local_model,
            "provider_host": HOSTED_HOST,
            "app_version": settings.app_version,
        }

    def test_a_base_url_without_a_host_names_no_provider(self, client, monkeypatch):
        _hosted(monkeypatch)
        monkeypatch.setattr(settings, "openrouter_base_url", "not a url")

        payload = client.get("/api/v1/demo/deployment").json()

        assert payload["hosted_llm"] is True
        assert "provider_host" not in payload

    @pytest.mark.parametrize(
        ("mode", "hosted"), [("local", False), ("remote", True), ("hybrid", True)]
    )
    def test_production_returns_only_local_or_hosted(self, mode, hosted):
        """Public in production, without a key, and without the model, provider or version."""
        production = Settings(
            _env_file=None,
            app_env="production",
            api_key=PRODUCTION_API_KEY,
            privacy_local_only=mode == "local",
            llm_mode=mode,
            openrouter_model=HOSTED_MODEL,
            openrouter_api_key=HOSTED_KEY,
            openrouter_base_url=HOSTED_BASE_URL,
        )

        response = TestClient(create_app(production)).get("/api/v1/demo/deployment")

        assert response.status_code == 200
        assert response.json() == {"llm_mode": mode, "hosted_llm": hosted}
        for detail in (HOSTED_MODEL, HOSTED_HOST, production.llm_local_model):
            assert detail not in response.text
        _assert_no_configuration_leaks(response.text)

    def test_contacts_no_service(self, client, monkeypatch):
        _hosted(monkeypatch)

        with (
            patch.object(httpx.AsyncClient, "get", AsyncMock()) as get,
            patch.object(httpx.AsyncClient, "post", AsyncMock()) as post,
            patch("backend.app.kg.neo4j_adapter.get_neo4j_adapter") as neo4j,
        ):
            response = client.get("/api/v1/demo/deployment")

        assert response.status_code == 200
        get.assert_not_called()
        post.assert_not_called()
        neo4j.assert_not_called()

    def test_default_rate_limit_applies(self):
        limiter.enabled = True
        limited = TestClient(create_app(Settings(_env_file=None, rate_limit_default="2/minute")))

        codes = [limited.get("/api/v1/demo/deployment").status_code for _ in range(3)]

        assert codes == [200, 200, 429]

    def test_openapi_lists_the_public_route(self):
        operation = create_app().openapi()["paths"]["/api/v1/demo/deployment"]["get"]

        assert operation["tags"] == ["Demo Readiness"]
        assert "401" not in operation["responses"]
        schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/DeploymentResponse"}


def _demo_status_with_seeded_stores(client, monkeypatch) -> dict:
    """GET /api/v1/demo/status with healthy stores and a valid eval (the LLM check is real)."""

    async def ok_service():
        return demo.DemoServiceStatus(status="ok")

    monkeypatch.setattr(demo, "_check_neo4j", ok_service)
    monkeypatch.setattr(demo, "_check_opensearch", ok_service)
    monkeypatch.setattr(
        demo,
        "_subject_statuses",
        lambda: [demo.DemoSubjectStatus(id="us_history", name="US History", status="ok")],
    )
    monkeypatch.setattr(demo, "_latest_eval_status", lambda: demo.DemoEvalStatus(status="ok"))
    return client.get("/api/v1/demo/status").json()


@pytest.mark.unit
class TestRemoteModeDemoStatus:
    """A hosted model that rejects the key or the model is not ready, with the fix (#353)."""

    @pytest.mark.parametrize(
        ("provider_status", "setting"),
        [(401, "OPENROUTER_API_KEY"), (403, "OPENROUTER_API_KEY"), (404, "OPENROUTER_MODEL")],
    )
    def test_rejected_key_or_model_is_not_ready_and_names_the_setting(
        self, client, monkeypatch, hosted_llm, provider_status, setting
    ):
        hosted_llm.status = provider_status

        payload = _demo_status_with_seeded_stores(client, monkeypatch)

        assert payload["status"] == "not_ready"
        assert payload["script_readiness"]["llm_ready"] is False
        assert payload["services"]["ollama"]["status"] == "error"
        assert setting in payload["services"]["ollama"]["message"]
        assert len(payload["next_actions"]) == 1
        assert setting in payload["next_actions"][0]
        assert HOSTED_LLM_KEY not in str(payload)

    def test_busy_provider_needs_attention_but_is_not_a_configuration_error(
        self, client, monkeypatch, hosted_llm
    ):
        hosted_llm.status = 503

        payload = _demo_status_with_seeded_stores(client, monkeypatch)

        assert payload["status"] == "degraded"
        assert payload["script_readiness"]["llm_ready"] is False
        assert payload["next_actions"] == [
            "The hosted LLM provider is not answering reliably; check its status and look "
            "again in a minute."
        ]

    def test_accepted_key_and_model_is_ready(self, client, monkeypatch, hosted_llm):
        payload = _demo_status_with_seeded_stores(client, monkeypatch)

        assert payload["status"] == "ready"
        assert payload["script_readiness"]["llm_ready"] is True
        assert payload["next_actions"] == []


def _ollama_tags(*names: str) -> httpx.Response:
    return httpx.Response(200, json={"models": [{"name": name} for name in names]})


@pytest.mark.unit
class TestLlmCheck:
    """The LLM check follows LLM_MODE: Ollama probe, or the configured hosted model."""

    def test_remote_mode_is_ready_when_the_provider_accepts_key_and_model(self, hosted_llm):
        """Rewritten for #353: remote mode used to be "ready" without any request, so a
        rejected key or an unknown model showed as ready. Now one small request is made
        (and cached); Ollama is still not asked.
        """
        with patch.object(httpx.AsyncClient, "get", AsyncMock()) as get:
            status = asyncio.run(demo._check_llm())

        assert status.status == "ok"
        assert status.message == (
            f"remote model {HOSTED_LLM_MODEL} via {HOSTED_LLM_HOST} (PRIVACY_LOCAL_ONLY=false)"
        )
        assert HOSTED_LLM_KEY not in status.message
        assert len(hosted_llm.requests) == 1
        get.assert_not_called()

    @pytest.mark.parametrize(
        ("provider_status", "setting"),
        [(401, "OPENROUTER_API_KEY"), (402, "OPENROUTER_API_KEY"), (404, "OPENROUTER_MODEL")],
    )
    def test_remote_mode_reports_a_rejected_key_or_model(
        self, hosted_llm, provider_status, setting
    ):
        hosted_llm.status = provider_status
        hosted_llm.reply = '{"error": "rejected sk-provider-echo"}'

        status = asyncio.run(demo._check_llm())

        assert status.status == "error"
        assert status.message is not None
        assert setting in status.message and HOSTED_LLM_MODEL in status.message
        assert HOSTED_LLM_KEY not in status.message
        assert "sk-provider-echo" not in status.message

    def test_remote_mode_busy_provider_is_degraded(self, hosted_llm):
        hosted_llm.status = 429

        status = asyncio.run(demo._check_llm())

        assert status.status == "degraded"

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
