"""
Tests for the hosted-model readiness check (backend/app/nlp/llm_probe.py, #353).

Covers the request (built exactly like a real call), the status table, the cache lifetimes,
single flight, rejections recorded from real calls, and the cases that send nothing.
"""

import asyncio

import aiohttp
import pytest

from backend.app.core.exceptions import LLMProviderRejectedError
from backend.app.core.settings import settings
from backend.app.nlp import llm_probe
from backend.app.nlp.llm_client import LLMClient
from backend.app.nlp.llm_probe import (
    NOT_OK_TTL_SECONDS,
    OK_TTL_SECONDS,
    PROBE_MAX_TOKENS,
    PROBE_PROMPT,
    PROBE_TIMEOUT_SECONDS,
    RemoteLLMProbe,
)
from backend.tests.fake_llm_provider import HOSTED_LLM_HOST, HOSTED_LLM_KEY

SECRET_REPLY = '{"error": {"message": "Incorrect API key provided: sk-provider-echo"}}'
# OpenRouter's answer to a model ID it does not have (HTTP 400)
UNKNOWN_MODEL_REPLY = (
    '{"error": {"message": "example/hosted-test-model is not a valid model ID", "code": 400}}'
)
# OpenRouter's 403 when moderation flags the input of a moderated model
MODERATION_REPLY = (
    '{"error": {"code": 403, "message": "example/hosted-test-model requires moderation", '
    '"metadata": {"reasons": ["harassment"], "flagged_input": "sk-provider-echo...", '
    '"provider_name": "Example", "model_slug": "example/hosted-test-model"}}}'
)


class FakeClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(llm_probe.remote_llm_probe, "clock", fake)
    return fake


def _check():
    return asyncio.run(llm_probe.check_remote_llm())


def _assert_public(text: str) -> None:
    """Messages name settings, never the key, the provider's reply or the host."""
    for leaked in (HOSTED_LLM_KEY, "sk-provider-echo", HOSTED_LLM_HOST):
        assert leaked not in text


@pytest.mark.unit
class TestRequest:
    """The probe is a real chat completion, built by the same code as real calls."""

    @pytest.mark.parametrize("send_temperature", [True, False])
    def test_request_matches_the_real_call_builder(self, hosted_llm, send_temperature):
        settings.openrouter_send_temperature = send_temperature

        result = _check()

        assert result.status == "ok"
        url, payload, headers, ssl_param = LLMClient(mode="remote")._openrouter_request(
            PROBE_PROMPT, None, settings.llm_temperature, PROBE_MAX_TOKENS, stream=False
        )
        [request] = hosted_llm.requests
        assert request["url"] == url == "https://llm.example.test/v1/chat/completions"
        assert request["json"] == payload
        assert request["headers"] == headers
        assert request["headers"]["Authorization"] == f"Bearer {HOSTED_LLM_KEY}"
        assert request["ssl"] == ssl_param
        assert request["json"]["model"] == settings.openrouter_model
        assert request["json"]["max_tokens"] == PROBE_MAX_TOKENS
        assert "stream" not in request["json"]
        assert ("temperature" in request["json"]) is send_temperature
        assert request["timeout"].total == PROBE_TIMEOUT_SECONDS

    def test_a_failure_is_not_retried(self, hosted_llm):
        settings.llm_retry_attempts = 3
        hosted_llm.status = 503

        _check()

        assert len(hosted_llm.requests) == 1


@pytest.mark.unit
class TestStatusTable:
    """Provider reply -> readiness status."""

    def test_200_is_ok(self, hosted_llm):
        result = _check()

        assert result.status == "ok"
        assert result.fix is None
        assert result.latency_ms is not None

    @pytest.mark.parametrize(
        ("status", "setting"),
        [
            (401, "OPENROUTER_API_KEY"),
            (402, "OPENROUTER_API_KEY"),
            (403, "OPENROUTER_API_KEY"),
            (404, "OPENROUTER_MODEL"),
        ],
    )
    def test_a_rejected_key_account_or_model_is_an_error(
        self, hosted_llm, captured_logs, status, setting
    ):
        hosted_llm.status = status
        hosted_llm.reply = SECRET_REPLY

        result = _check()

        assert result.status == "error"
        assert setting in result.message and f"HTTP {status}" in result.message
        assert result.fix is not None and setting in result.fix
        _assert_public(result.message + result.fix)
        record = next(m.record for m in captured_logs if "rejected the configured" in m)
        assert record["level"].name == "ERROR"
        assert HOSTED_LLM_HOST in record["message"] and "sk-provider-echo" in record["message"]

    def test_400_is_an_error_and_names_model_and_temperature(self, hosted_llm, captured_logs):
        """A 400 used to be "degraded" (200 from /health/ready). The request has a fixed
        prompt and is built like every real call, so a 400 to it is never transient: every
        real call is refused the same way (review of #353).
        """
        hosted_llm.status = 400
        hosted_llm.reply = SECRET_REPLY

        result = _check()

        assert result.status == "error"
        assert "OPENROUTER_MODEL" in result.message and "HTTP 400" in result.message
        assert "OPENROUTER_SEND_TEMPERATURE" in result.message
        assert result.fix is not None and "OPENROUTER_SEND_TEMPERATURE" in result.fix
        _assert_public(result.message + result.fix)
        record = next(m.record for m in captured_logs if "refused the request" in m)
        assert record["level"].name == "ERROR"
        assert "sk-provider-echo" in record["message"]  # the reply goes to the log only

    def test_openrouter_unknown_model_400_is_an_error_naming_the_model(
        self, hosted_llm, captured_logs
    ):
        """OpenRouter, the default OPENROUTER_BASE_URL, answers an unknown model with 400."""
        hosted_llm.status = 400
        hosted_llm.reply = UNKNOWN_MODEL_REPLY

        result = _check()

        assert result.status == "error"
        assert result.message == (
            "The LLM provider does not know the configured model (HTTP 400); check "
            "OPENROUTER_MODEL and OPENROUTER_BASE_URL"
        )
        assert result.fix is not None and "OPENROUTER_MODEL" in result.fix
        _assert_public(result.message + result.fix)
        record = next(m.record for m in captured_logs if "rejected the configured" in m)
        assert record["level"].name == "ERROR"
        assert "not a valid model ID" in record["message"]

    def test_a_403_is_an_error_whatever_its_reply(self, hosted_llm):
        """Moderation does not flag the fixed prompt: a 403 to it refuses the key or model."""
        hosted_llm.status = 403
        hosted_llm.reply = MODERATION_REPLY

        result = _check()

        assert result.status == "error"
        assert "OPENROUTER_API_KEY" in result.message and "OPENROUTER_MODEL" in result.message
        assert result.fix is not None and "OPENROUTER_API_KEY" in result.fix

    def test_a_long_reply_is_logged_cut_to_500_characters(self, hosted_llm, captured_logs):
        hosted_llm.status = 502
        hosted_llm.reply = "<html>" + "x" * 10_000

        _check()

        record = next(m.record for m in captured_logs if "answered HTTP 502" in m)
        assert record["message"].endswith("<html>" + "x" * 494)

    @pytest.mark.parametrize("status", [408, 429, 500, 502, 503])
    def test_busy_or_failing_provider_is_degraded(self, hosted_llm, status):
        hosted_llm.status = status
        hosted_llm.reply = SECRET_REPLY

        result = _check()

        assert result.status == "degraded"
        assert f"HTTP {status}" in result.message
        _assert_public(result.message + str(result.fix))

    @pytest.mark.parametrize(
        "error",
        [TimeoutError(), aiohttp.ClientConnectionError(f"Cannot connect to {HOSTED_LLM_HOST}")],
        ids=["timeout", "unreachable"],
    )
    def test_no_answer_is_degraded(self, hosted_llm, error):
        hosted_llm.error = error

        result = _check()

        assert result.status == "degraded"
        _assert_public(result.message + str(result.fix))

    def test_an_unexpected_failure_is_degraded_not_raised(self, hosted_llm, monkeypatch):
        async def broken():
            raise RuntimeError("bug")

        monkeypatch.setattr(llm_probe, "_send_probe", broken)

        assert _check().status == "degraded"


@pytest.mark.unit
class TestCache:
    """300 s after ok, 60 s otherwise, per configuration, one request at a time."""

    def test_ok_is_kept_for_five_minutes(self, hosted_llm, clock):
        _check()
        clock.now += OK_TTL_SECONDS - 1
        _check()
        assert len(hosted_llm.requests) == 1

        clock.now += 1
        _check()
        assert len(hosted_llm.requests) == 2

    @pytest.mark.parametrize("status", [401, 429])
    def test_a_failure_is_kept_for_one_minute(self, hosted_llm, clock, status):
        hosted_llm.status = status
        _check()
        clock.now += NOT_OK_TTL_SECONDS - 1
        _check()
        assert len(hosted_llm.requests) == 1

        hosted_llm.status = 200
        clock.now += 1
        assert _check().status == "ok"
        assert len(hosted_llm.requests) == 2

    def test_twelve_requests_an_hour_at_most_while_polled(self, hosted_llm, clock):
        for _ in range(3600):  # polled every second for an hour
            _check()
            clock.now += 1

        assert len(hosted_llm.requests) == 3600 // OK_TTL_SECONDS

    def test_a_settings_change_is_checked_again(self, hosted_llm):
        _check()
        settings.openrouter_model = "example/another-model"
        _check()

        assert [r["json"]["model"] for r in hosted_llm.requests] == [
            "example/hosted-test-model",
            "example/another-model",
        ]

    def test_a_new_key_is_checked_again(self, hosted_llm):
        _check()
        settings.openrouter_api_key = HOSTED_LLM_KEY + "-rotated"
        _check()

        assert [r["headers"]["Authorization"] for r in hosted_llm.requests] == [
            f"Bearer {HOSTED_LLM_KEY}",
            f"Bearer {HOSTED_LLM_KEY}-rotated",
        ]

    def test_the_cached_configuration_never_shows_the_key(self, hosted_llm):
        """The cache compares the key; it neither hashes nor prints it (code scanning)."""
        configuration = llm_probe._configuration()

        assert HOSTED_LLM_KEY not in repr(configuration)
        assert configuration == llm_probe._configuration()
        settings.openrouter_api_key = HOSTED_LLM_KEY + "-rotated"
        assert configuration != llm_probe._configuration()

    def test_concurrent_checks_share_one_request(self, hosted_llm):
        hosted_llm.delay = 0.05

        async def five_at_once():
            return await asyncio.gather(*(llm_probe.check_remote_llm() for _ in range(5)))

        results = asyncio.run(five_at_once())

        assert len(hosted_llm.requests) == 1
        assert {r.status for r in results} == {"ok"}

    def test_a_probe_can_run_on_a_new_event_loop(self, hosted_llm, clock):
        """Each TestClient request (and each asyncio.run) has its own loop."""
        hosted_llm.delay = 0.01

        async def two_at_once():
            return await asyncio.gather(llm_probe.check_remote_llm(), llm_probe.check_remote_llm())

        asyncio.run(two_at_once())
        clock.now += OK_TTL_SECONDS
        asyncio.run(two_at_once())

        assert len(hosted_llm.requests) == 2


@pytest.mark.unit
class TestRecordedRejection:
    """A rejection seen on a real call is an error at once, without a request."""

    def test_recorded_rejection_overrides_ok_and_sends_nothing(self, hosted_llm, clock):
        assert _check().status == "ok"

        llm_probe.record_rejection(LLMProviderRejectedError(404, HOSTED_LLM_HOST))
        result = _check()

        assert result.status == "error"
        assert "OPENROUTER_MODEL" in result.message
        assert len(hosted_llm.requests) == 1

        clock.now += NOT_OK_TTL_SECONDS
        assert _check().status == "ok"
        assert len(hosted_llm.requests) == 2

    def test_an_unknown_model_400_on_a_real_call_is_recorded(self, hosted_llm):
        llm_probe.record_rejection(LLMProviderRejectedError(400, HOSTED_LLM_HOST, "model"))

        result = _check()

        assert result.status == "error"
        assert "OPENROUTER_MODEL" in result.message
        assert hosted_llm.requests == []

    @pytest.mark.parametrize("reason", [None, "request"], ids=["access", "moderation"])
    def test_a_403_on_a_real_call_is_left_to_the_check(self, hosted_llm, reason):
        """A real call's 403 can come from its content (OpenRouter's moderation answers
        403), so it does not set readiness: the check's own fixed request decides (review
        of #353; one flagged question used to make /health/ready 503 for a minute).
        """
        llm_probe.record_rejection(LLMProviderRejectedError(403, HOSTED_LLM_HOST, reason))

        assert llm_probe.remote_llm_probe.latest() is None
        assert _check().status == "ok"
        assert len(hosted_llm.requests) == 1

    def test_latest_needs_no_request(self, hosted_llm):
        assert llm_probe.remote_llm_probe.latest() is None

        llm_probe.record_rejection(LLMProviderRejectedError(401, HOSTED_LLM_HOST))

        latest = llm_probe.remote_llm_probe.latest()
        assert latest is not None and latest.status == "error"
        assert latest.fix is not None and "OPENROUTER_API_KEY" in latest.fix
        assert hosted_llm.requests == []


@pytest.mark.unit
class TestNothingIsSent:
    """No key, no model or PRIVACY_LOCAL_ONLY: an error, and no request."""

    @pytest.mark.parametrize(
        ("setting", "value", "named"),
        [
            ("openrouter_api_key", "", "OPENROUTER_API_KEY"),
            ("openrouter_model", "", "OPENROUTER_MODEL"),
            ("privacy_local_only", True, "PRIVACY_LOCAL_ONLY"),
        ],
    )
    def test_unusable_configuration_sends_nothing(self, hosted_llm, setting, value, named):
        setattr(settings, setting, value)

        result = _check()

        assert result.status == "error"
        assert named in result.message
        assert result.fix is not None
        assert hosted_llm.requests == []

    def test_a_private_probe_instance_starts_empty(self):
        probe = RemoteLLMProbe(clock=FakeClock())

        assert probe._fresh() is None
