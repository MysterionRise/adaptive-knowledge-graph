"""
Tests for the LLM client module.

Tests cover:
- Initialization with default settings and custom overrides
- Mode-based dispatch routing (local, remote, hybrid)
- Ollama generate: success, error status, connection error, payload options
- OpenRouter generate: success, error status, missing API key
- Hybrid fallback: local failure cascading to remote (never after partial streams)
- PRIVACY_LOCAL_ONLY: no remote call or fallback is ever attempted
- Provider/model reporting (local, remote, fallback)
- Ollama streaming: NDJSON token yielding, done flag, connection error
- OpenRouter streaming: SSE token yielding, [DONE] sentinel, missing API key
- answer_question: prompt construction, generate call, return structure
- _build_answer_prompts: default/custom system prompt, context formatting, attribution
"""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from backend.app.core.exceptions import (
    LLMConnectionError,
    LLMGenerationError,
    LLMNotConfiguredError,
    LLMProviderRejectedError,
    LLMTimeoutError,
)
from backend.app.nlp import llm_client as llm_client_module
from backend.app.nlp.llm_client import (
    LLMClient,
    LLMResult,
    LLMStreamInfo,
    RemoteLLMDisabledError,
)

REMOTE_MODEL = "mistralai/mixtral-8x7b-instruct"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def llm_settings():
    """Patch the client's settings for the whole test (privacy off, no retry waits)."""
    with patch("backend.app.nlp.llm_client.settings") as mock_settings:
        mock_settings.llm_mode = "local"
        mock_settings.llm_local_model = "test-model"
        mock_settings.llm_ollama_host = "http://localhost:11434"
        mock_settings.openrouter_api_key = "test-key"
        mock_settings.openrouter_base_url = "https://openrouter.ai/api/v1"
        mock_settings.openrouter_model = REMOTE_MODEL
        mock_settings.openrouter_verify_ssl = True
        mock_settings.openrouter_send_temperature = True
        mock_settings.privacy_local_only = False
        mock_settings.llm_temperature = 0.1
        mock_settings.llm_seed = None
        mock_settings.llm_timeout = 60
        mock_settings.llm_stream_timeout = 120
        mock_settings.llm_retry_attempts = 1  # fast tests, no real retries
        mock_settings.llm_retry_min_wait = 0
        mock_settings.llm_retry_max_wait = 0
        yield mock_settings


def _make_client(mode="local", model_name="test-model", api_key="test-key"):
    """Create an LLMClient from the patched settings."""
    llm_client_module.settings.llm_mode = mode
    llm_client_module.settings.openrouter_api_key = api_key
    return LLMClient(mode=mode, model_name=model_name)


def _failing_stream(error: Exception, tokens_before: tuple[str, ...] = ()):
    """Build an async generator function that yields some tokens, then raises."""

    async def stream(*args, **kwargs):
        for token in tokens_before:
            yield token
        raise error

    return stream


def _token_stream(*tokens: str):
    async def stream(*args, **kwargs):
        for token in tokens:
            yield token

    return stream


def _mock_aiohttp_response(status=200, json_data=None, text_data="", content_lines=None):
    """
    Build a mock aiohttp response object.

    Args:
        status: HTTP status code.
        json_data: Data returned by response.json().
        text_data: Data returned by response.text().
        content_lines: List of bytes lines for streaming (async iterator).
    """
    mock_response = AsyncMock()
    mock_response.status = status
    mock_response.json = AsyncMock(return_value=json_data or {})
    mock_response.text = AsyncMock(return_value=text_data)
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)

    if content_lines is not None:

        class _AsyncLineIterator:
            def __init__(self, lines):
                self._lines = iter(lines)

            def __aiter__(self):
                return self

            async def __anext__(self):
                try:
                    return next(self._lines)
                except StopIteration as err:
                    raise StopAsyncIteration from err

        mock_response.content = _AsyncLineIterator(content_lines)

    return mock_response


def _mock_aiohttp_session(mock_response):
    """Build a mock aiohttp.ClientSession wrapping a response."""
    mock_session = AsyncMock()
    mock_session.post = MagicMock(return_value=mock_response)
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    return mock_session


# ===========================================================================
# 1. Initialization
# ===========================================================================


@pytest.mark.unit
class TestLLMClientInit:
    """Tests for LLMClient.__init__ defaults and overrides."""

    def test_defaults_from_settings(self, llm_settings):
        """Init without arguments should pull from settings."""
        llm_settings.llm_local_model = "llama3.1:8b"

        client = LLMClient()

        assert client.mode == "local"
        assert client.model_name == "llama3.1:8b"
        assert client.local_model == "llama3.1:8b"
        assert client.remote_model == REMOTE_MODEL
        assert client.ollama_host == "http://localhost:11434"

    def test_custom_mode_and_model(self):
        """In remote mode model_name overrides the OpenRouter model."""
        client = _make_client(mode="remote", model_name="my-custom-model")
        assert client.mode == "remote"
        assert client.model_name == "my-custom-model"
        assert client.remote_model == "my-custom-model"

    def test_hybrid_mode(self):
        """Hybrid mode should be accepted; the primary model is the local one."""
        client = _make_client(mode="hybrid")
        assert client.mode == "hybrid"
        assert client.model_name == "test-model"
        assert client.remote_model == REMOTE_MODEL

    def test_remote_mode_reports_remote_model(self, llm_settings):
        """Without an override, remote mode reports the OpenRouter model, not Ollama's."""
        llm_settings.llm_mode = "remote"

        client = LLMClient()

        assert client.model_name == REMOTE_MODEL


# ===========================================================================
# 2. generate() dispatch
# ===========================================================================


@pytest.mark.unit
class TestGenerateDispatch:
    """Tests that generate() routes to the correct backend."""

    @pytest.mark.asyncio
    async def test_local_mode_calls_ollama(self):
        """Local mode should dispatch to _generate_ollama."""
        client = _make_client(mode="local")
        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_ollama:
            mock_ollama.return_value = "local answer"
            result = await client.generate("test prompt")

        assert result == "local answer"
        mock_ollama.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_remote_mode_calls_openrouter(self):
        """Remote mode should dispatch to _generate_openrouter."""
        client = _make_client(mode="remote")
        with patch.object(
            client, "_generate_openrouter", new_callable=AsyncMock
        ) as mock_openrouter:
            mock_openrouter.return_value = "remote answer"
            result = await client.generate("test prompt")

        assert result == "remote answer"
        mock_openrouter.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_hybrid_mode_tries_local_first(self):
        """Hybrid mode should try local first."""
        client = _make_client(mode="hybrid")
        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_ollama:
            mock_ollama.return_value = "local answer"
            result = await client.generate("test prompt")

        assert result == "local answer"
        mock_ollama.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_generate_passes_temperature(self):
        """Custom temperature should be forwarded to the backend."""
        client = _make_client(mode="local")
        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_ollama:
            mock_ollama.return_value = "answer"
            await client.generate("prompt", temperature=0.7)

        call_args = mock_ollama.call_args
        assert call_args[0][2] == 0.7  # third positional arg is temperature


# ===========================================================================
# 3. _generate_ollama
# ===========================================================================


@pytest.mark.unit
class TestGenerateOllama:
    """Tests for Ollama generate endpoint."""

    @pytest.mark.asyncio
    async def test_success(self):
        """Successful Ollama response should return the 'response' field."""
        client = _make_client(mode="local")
        mock_response = _mock_aiohttp_response(
            status=200, json_data={"response": "Ollama says hello"}
        )
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await client._generate_ollama("test prompt", "system", 0.1)

        assert result == "Ollama says hello"

    @pytest.mark.asyncio
    async def test_empty_response_field(self):
        """Missing 'response' key should return empty string."""
        client = _make_client(mode="local")
        mock_response = _mock_aiohttp_response(status=200, json_data={})
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await client._generate_ollama("test prompt", None, 0.1)

        assert result == ""

    @pytest.mark.asyncio
    async def test_error_status_raises_generation_error(self):
        """Non-200 status should raise LLMGenerationError."""
        client = _make_client(mode="local")
        mock_response = _mock_aiohttp_response(status=500, text_data="Internal Server Error")
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMGenerationError, match="Ollama API error"):
                await client._generate_ollama("test prompt", None, 0.1)

    @pytest.mark.asyncio
    async def test_connection_error_raises_llm_connection_error(self):
        """aiohttp.ClientError should be wrapped in LLMConnectionError."""
        client = _make_client(mode="local")

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=aiohttp.ClientError("Connection refused"))
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMConnectionError, match="Ollama connection failed"):
                await client._generate_ollama("test prompt", None, 0.1)

    @pytest.mark.asyncio
    async def test_system_prompt_included_in_payload(self):
        """System prompt should be forwarded in the POST payload."""
        client = _make_client(mode="local")
        mock_response = _mock_aiohttp_response(status=200, json_data={"response": "ok"})
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._generate_ollama("my prompt", "be helpful", 0.5)

        # Inspect the json payload passed to session.post
        post_call = mock_session.post
        post_call.assert_called_once()
        call_kwargs = post_call.call_args
        payload = call_kwargs[1]["json"] if "json" in call_kwargs[1] else call_kwargs[0][1]
        assert payload["system"] == "be helpful"
        assert payload["prompt"] == "my prompt"
        assert payload["options"]["temperature"] == 0.5
        assert payload["stream"] is False


# ===========================================================================
# 4. _generate_openrouter
# ===========================================================================


@pytest.mark.unit
class TestGenerateOpenRouter:
    """Tests for OpenRouter generate endpoint."""

    @pytest.mark.asyncio
    async def test_success(self):
        """Successful OpenRouter response should extract message content."""
        client = _make_client(mode="remote", api_key="sk-test-123")
        json_data = {"choices": [{"message": {"content": "OpenRouter says hello"}}]}
        mock_response = _mock_aiohttp_response(status=200, json_data=json_data)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await client._generate_openrouter("prompt", "system", 0.1, 1024)

        assert result == "OpenRouter says hello"

    @pytest.mark.asyncio
    async def test_error_status_raises_generation_error(self):
        """Non-200 status should raise LLMGenerationError.

        The message names the configured host, not "OpenRouter" (OPENROUTER_BASE_URL can
        point at any provider), and leaves the provider's reply to the log (#353).
        """
        client = _make_client(mode="remote", api_key="sk-test-123")
        mock_response = _mock_aiohttp_response(status=429, text_data="Rate limit exceeded")
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(
                LLMGenerationError, match=r"^LLM provider openrouter\.ai error \(429\)$"
            ) as excinfo:
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        assert not isinstance(excinfo.value, LLMProviderRejectedError)

    @pytest.mark.asyncio
    async def test_missing_api_key_names_the_setting(self):
        """An empty key raises a configuration error that names OPENROUTER_API_KEY, before
        any HTTP call (#353 review: it read "LLM service temporarily unavailable").
        """
        client = _make_client(mode="remote", api_key="")
        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(LLMNotConfiguredError, match=r"^OPENROUTER_API_KEY is not set$"):
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_model_names_the_setting(self, llm_settings):
        llm_settings.openrouter_model = ""
        client = _make_client(mode="remote", model_name=None, api_key="sk-test")
        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(LLMNotConfiguredError, match=r"^OPENROUTER_MODEL is not set$"):
                await client.generate("prompt")

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_connection_error_raises_llm_connection_error(self):
        """aiohttp.ClientError should be wrapped in LLMConnectionError."""
        client = _make_client(mode="remote", api_key="sk-test-123")

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=aiohttp.ClientError("timeout"))
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMConnectionError, match="OpenRouter connection failed"):
                await client._generate_openrouter("prompt", None, 0.1, 1024)

    @pytest.mark.asyncio
    async def test_system_prompt_in_messages(self):
        """System prompt should appear as the first message."""
        client = _make_client(mode="remote", api_key="sk-test-123")
        json_data = {"choices": [{"message": {"content": "ok"}}]}
        mock_response = _mock_aiohttp_response(status=200, json_data=json_data)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._generate_openrouter("user prompt", "system prompt", 0.2, 512)

        call_kwargs = mock_session.post.call_args[1]
        payload = call_kwargs["json"]
        assert payload["messages"][0] == {"role": "system", "content": "system prompt"}
        assert payload["messages"][1] == {"role": "user", "content": "user prompt"}
        assert payload["temperature"] == 0.2
        assert payload["max_tokens"] == 512

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stream", [False, True])
    async def test_temperature_is_left_out_when_the_provider_rejects_it(self, stream):
        # OPENROUTER_SEND_TEMPERATURE=false, for Claude 5.x on Anthropic's endpoint
        llm_client_module.settings.openrouter_send_temperature = False
        client = _make_client(mode="remote", api_key="sk-test-123")

        _, payload, _, _ = client._openrouter_request("user prompt", None, 0.3, 512, stream=stream)

        assert "temperature" not in payload
        assert payload["max_tokens"] == 512
        assert payload.get("stream", False) is stream

    @pytest.mark.asyncio
    async def test_no_system_prompt_omits_system_message(self):
        """When system_prompt is None, messages should only contain user."""
        client = _make_client(mode="remote", api_key="sk-test-123")
        json_data = {"choices": [{"message": {"content": "ok"}}]}
        mock_response = _mock_aiohttp_response(status=200, json_data=json_data)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._generate_openrouter("user prompt", None, 0.1, 1024)

        call_kwargs = mock_session.post.call_args[1]
        payload = call_kwargs["json"]
        assert len(payload["messages"]) == 1
        assert payload["messages"][0]["role"] == "user"

    @pytest.mark.asyncio
    async def test_authorization_header(self):
        """Authorization header should contain the API key."""
        client = _make_client(mode="remote", api_key="sk-secret-key")
        json_data = {"choices": [{"message": {"content": "ok"}}]}
        mock_response = _mock_aiohttp_response(status=200, json_data=json_data)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._generate_openrouter("prompt", None, 0.1, 1024)

        call_kwargs = mock_session.post.call_args[1]
        assert call_kwargs["headers"]["Authorization"] == "Bearer sk-secret-key"


@pytest.mark.unit
class TestProviderRejection:
    """A hosted provider's 401/402/403/404 is a configuration error (#353).

    It used to surface as "OpenRouter API error (401): <reply>", which the routes reported
    as "temporarily unavailable" and which named the wrong provider for other base URLs.
    """

    BASE_URL = "https://llm.example.test/v1"
    REPLY = '{"error": {"message": "invalid x-api-key sk-provider-echo"}}'

    async def _call(self, client, stream: bool) -> None:
        if stream:
            async for _ in client._stream_openrouter("prompt", None, 0.1, 1024):
                pass  # pragma: no cover
        else:
            await client._generate_openrouter("prompt", None, 0.1, 1024)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stream", [False, True], ids=["generate", "stream"])
    @pytest.mark.parametrize(
        ("status", "setting"),
        [
            (401, "OPENROUTER_API_KEY"),
            (402, "OPENROUTER_API_KEY"),
            (403, "OPENROUTER_API_KEY"),
            (404, "OPENROUTER_MODEL"),
        ],
    )
    async def test_rejection_names_the_setting_and_logs_the_reply(
        self, captured_logs, status, setting, stream
    ):
        llm_client_module.settings.openrouter_base_url = self.BASE_URL
        client = _make_client(mode="remote", api_key="sk-configured-secret")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=status, text_data=self.REPLY)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMProviderRejectedError) as excinfo:
                await self._call(client, stream)

        error = excinfo.value
        assert (error.status, error.host) == (status, "llm.example.test")
        assert isinstance(error, LLMGenerationError)  # every route still catches it
        message = str(error)
        assert setting in message and f"HTTP {status}" in message
        for leaked in ("sk-configured-secret", "sk-provider-echo", "llm.example.test"):
            assert leaked not in message
        record = next(m.record for m in captured_logs if "rejected the configured" in m)
        assert record["level"].name == "ERROR"
        assert "llm.example.test" in record["message"]
        assert "sk-provider-echo" in record["message"]  # the reply goes to the log only

    @pytest.mark.asyncio
    async def test_a_rejection_is_not_retried(self):
        llm_client_module.settings.llm_retry_attempts = 3
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(_mock_aiohttp_response(status=401))

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMProviderRejectedError):
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        assert mock_session.post.call_count == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [400, 408, 429, 500, 503])
    async def test_other_statuses_stay_generation_errors(self, status):
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=status, text_data=self.REPLY)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMGenerationError) as excinfo:
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        assert not isinstance(excinfo.value, LLMProviderRejectedError)
        assert "sk-provider-echo" not in str(excinfo.value)

    # OpenRouter's answer to a model ID it does not have: HTTP 400, not 404
    UNKNOWN_MODEL_REPLY = (
        '{"error": {"message": "example/no-such-model is not a valid model ID", "code": 400}}'
    )
    # OpenRouter's 403 when moderation flags the input of a moderated model
    MODERATION_REPLY = (
        '{"error": {"code": 403, "message": "example/model requires moderation", '
        '"metadata": {"reasons": ["harassment"], "flagged_input": "sk-provider-echo...", '
        '"provider_name": "Example", "model_slug": "example/model"}}}'
    )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stream", [False, True], ids=["generate", "stream"])
    async def test_openrouter_unknown_model_400_is_a_model_rejection(self, captured_logs, stream):
        """Review of #353: OpenRouter, the default OPENROUTER_BASE_URL, answers an unknown
        model ID with 400, which used to read "temporarily unavailable".
        """
        llm_client_module.settings.openrouter_base_url = self.BASE_URL
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=400, text_data=self.UNKNOWN_MODEL_REPLY)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMProviderRejectedError) as excinfo:
                await self._call(client, stream)

        error = excinfo.value
        assert (error.status, error.reason) == (400, "model")
        assert error.holds_for_every_call  # readiness may show it at once
        assert str(error) == (
            "The LLM provider does not know the configured model (HTTP 400); check "
            "OPENROUTER_MODEL and OPENROUTER_BASE_URL"
        )
        record = next(m.record for m in captured_logs if "rejected the configured" in m)
        assert record["level"].name == "ERROR"
        assert "not a valid model ID" in record["message"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stream", [False, True], ids=["generate", "stream"])
    async def test_a_moderation_403_refuses_only_this_request(self, captured_logs, stream):
        """Review of #353: OpenRouter's moderation answers 403 for a flagged question. That
        is no key problem, so the message names no setting and readiness does not keep it.
        """
        llm_client_module.settings.openrouter_base_url = self.BASE_URL
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=403, text_data=self.MODERATION_REPLY)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMProviderRejectedError) as excinfo:
                await self._call(client, stream)

        error = excinfo.value
        assert (error.status, error.reason) == (403, "request")
        assert not error.holds_for_every_call
        assert str(error) == "The LLM provider's moderation refused this request (HTTP 403)"
        record = next(m.record for m in captured_logs if "refused this request" in m)
        assert record["level"].name == "WARNING"
        assert "llm.example.test" in record["message"]

    @pytest.mark.asyncio
    async def test_a_plain_403_refuses_the_key_or_model_but_does_not_hold_for_every_call(self):
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=403, text_data=self.REPLY)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMProviderRejectedError) as excinfo:
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        assert excinfo.value.reason == "access"
        assert "OPENROUTER_API_KEY" in str(excinfo.value)
        assert not excinfo.value.holds_for_every_call

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [401, 503])
    async def test_a_long_reply_is_logged_cut_to_500_characters(self, captured_logs, status):
        """Review of #353: real calls logged the whole reply, the readiness check 500
        characters; a proxy's HTML error page can be large.
        """
        client = _make_client(mode="remote", api_key="sk-test")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=status, text_data="<html>" + "x" * 10_000)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMGenerationError):
                await client._generate_openrouter("prompt", None, 0.1, 1024)

        record = next(m.record for m in captured_logs if f"(HTTP {status})" in m)
        assert record["message"].endswith(": <html>" + "x" * 494)


# ===========================================================================
# 5. Hybrid fallback
# ===========================================================================


@pytest.mark.unit
class TestHybridFallback:
    """Tests for hybrid mode: local fail -> remote fallback."""

    @pytest.mark.asyncio
    async def test_generate_falls_back_on_connection_error(self):
        """generate() should fall back to remote when local raises LLMConnectionError."""
        client = _make_client(mode="hybrid", api_key="sk-test")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.side_effect = LLMConnectionError("connection refused")
            mock_remote.return_value = "remote answer"

            result = await client.generate("test prompt")

        assert result == "remote answer"
        mock_local.assert_awaited_once()
        mock_remote.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_generate_falls_back_on_generation_error(self):
        """generate() should fall back to remote when local raises LLMGenerationError."""
        client = _make_client(mode="hybrid", api_key="sk-test")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.side_effect = LLMGenerationError("model not loaded")
            mock_remote.return_value = "remote answer"

            result = await client.generate("test prompt")

        assert result == "remote answer"

    @pytest.mark.asyncio
    async def test_stream_falls_back_on_connection_error(self):
        """generate_stream() should fall back to remote when local streaming fails."""
        client = _make_client(mode="hybrid", api_key="sk-test")

        async def failing_stream(*args, **kwargs):
            raise LLMConnectionError("connection refused")
            # Make this a generator by having an unreachable yield
            yield  # pragma: no cover

        async def remote_stream(*args, **kwargs):
            yield "remote"
            yield " token"

        with (
            patch.object(client, "_stream_ollama", side_effect=failing_stream),
            patch.object(client, "_stream_openrouter", side_effect=remote_stream),
        ):
            tokens = []
            async for token in client.generate_stream("test prompt"):
                tokens.append(token)

        assert tokens == ["remote", " token"]

    @pytest.mark.asyncio
    async def test_stream_falls_back_on_generation_error(self):
        """generate_stream() should fall back to remote when local raises LLMGenerationError."""
        client = _make_client(mode="hybrid", api_key="sk-test")

        async def failing_stream(*args, **kwargs):
            raise LLMGenerationError("model error")
            yield  # pragma: no cover

        async def remote_stream(*args, **kwargs):
            yield "fallback"

        with (
            patch.object(client, "_stream_ollama", side_effect=failing_stream),
            patch.object(client, "_stream_openrouter", side_effect=remote_stream),
        ):
            tokens = []
            async for token in client.generate_stream("test prompt"):
                tokens.append(token)

        assert tokens == ["fallback"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("missing", ["key", "model"])
    async def test_no_fallback_without_a_key_or_model(self, llm_settings, missing):
        """Without a key or a model the fallback cannot run: the local error is reported,
        as before, not the missing setting of a fallback the user may never have wanted.
        """
        if missing == "model":
            llm_settings.openrouter_model = ""
        client = _make_client(mode="hybrid", api_key="" if missing == "key" else "sk-test")

        with patch("aiohttp.ClientSession") as session_cls:
            with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local:
                mock_local.side_effect = LLMConnectionError("connection refused")
                with pytest.raises(LLMConnectionError, match="connection refused"):
                    await client.generate("prompt")
            with patch.object(
                client,
                "_stream_ollama",
                side_effect=_failing_stream(LLMConnectionError("stream refused")),
            ):
                with pytest.raises(LLMConnectionError, match="stream refused"):
                    async for _ in client.generate_stream("prompt"):
                        pass  # pragma: no cover

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_generate_local_succeeds_no_fallback(self):
        """When local succeeds in hybrid mode, remote should not be called."""
        client = _make_client(mode="hybrid", api_key="sk-test")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.return_value = "local answer"

            result = await client.generate("test prompt")

        assert result == "local answer"
        mock_remote.assert_not_awaited()


# ===========================================================================
# 6. _stream_ollama
# ===========================================================================


@pytest.mark.unit
class TestStreamOllama:
    """Tests for Ollama streaming (NDJSON)."""

    @pytest.mark.asyncio
    async def test_yields_tokens(self):
        """Should yield tokens from NDJSON response lines."""
        client = _make_client(mode="local")
        lines = [
            json.dumps({"response": "Hello", "done": False}).encode() + b"\n",
            json.dumps({"response": " world", "done": False}).encode() + b"\n",
            json.dumps({"response": "", "done": True}).encode() + b"\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_ollama("prompt", None, 0.1):
                tokens.append(token)

        assert tokens == ["Hello", " world"]

    @pytest.mark.asyncio
    async def test_handles_done_flag(self):
        """Should stop iterating when done=True."""
        client = _make_client(mode="local")
        lines = [
            json.dumps({"response": "first", "done": False}).encode() + b"\n",
            json.dumps({"response": "last", "done": True}).encode() + b"\n",
            json.dumps({"response": "should not appear", "done": False}).encode() + b"\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_ollama("prompt", None, 0.1):
                tokens.append(token)

        assert "should not appear" not in tokens
        assert tokens == ["first", "last"]

    @pytest.mark.asyncio
    async def test_skips_empty_lines(self):
        """Empty lines in the NDJSON stream should be ignored."""
        client = _make_client(mode="local")
        lines = [
            b"\n",
            json.dumps({"response": "token", "done": False}).encode() + b"\n",
            b"   \n",
            json.dumps({"response": "", "done": True}).encode() + b"\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_ollama("prompt", None, 0.1):
                tokens.append(token)

        assert tokens == ["token"]

    @pytest.mark.asyncio
    async def test_skips_invalid_json_lines(self):
        """Malformed JSON lines should be skipped without raising."""
        client = _make_client(mode="local")
        lines = [
            b"not valid json\n",
            json.dumps({"response": "valid", "done": False}).encode() + b"\n",
            json.dumps({"response": "", "done": True}).encode() + b"\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_ollama("prompt", None, 0.1):
                tokens.append(token)

        assert tokens == ["valid"]

    @pytest.mark.asyncio
    async def test_error_status_raises_generation_error(self):
        """Non-200 status should raise LLMGenerationError."""
        client = _make_client(mode="local")
        mock_response = _mock_aiohttp_response(status=500, text_data="Internal Error")
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMGenerationError, match="Ollama API error"):
                async for _ in client._stream_ollama("prompt", None, 0.1):
                    pass  # pragma: no cover

    @pytest.mark.asyncio
    async def test_connection_error_raises_llm_connection_error(self):
        """aiohttp.ClientError should be wrapped in LLMConnectionError."""
        client = _make_client(mode="local")

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=aiohttp.ClientError("Connection refused"))
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMConnectionError, match="Ollama connection failed"):
                async for _ in client._stream_ollama("prompt", None, 0.1):
                    pass  # pragma: no cover


# ===========================================================================
# 7. _stream_openrouter
# ===========================================================================


@pytest.mark.unit
class TestStreamOpenRouter:
    """Tests for OpenRouter streaming (SSE)."""

    @pytest.mark.asyncio
    async def test_yields_tokens_from_sse(self):
        """Should yield tokens from SSE data lines."""
        client = _make_client(mode="remote", api_key="sk-test")
        lines = [
            b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n',
            b'data: {"choices":[{"delta":{"content":" world"}}]}\n',
            b"data: [DONE]\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_openrouter("prompt", None, 0.1, 1024):
                tokens.append(token)

        assert tokens == ["Hello", " world"]

    @pytest.mark.asyncio
    async def test_handles_done_sentinel(self):
        """Should stop iterating when [DONE] sentinel is received."""
        client = _make_client(mode="remote", api_key="sk-test")
        lines = [
            b'data: {"choices":[{"delta":{"content":"token"}}]}\n',
            b"data: [DONE]\n",
            b'data: {"choices":[{"delta":{"content":"after done"}}]}\n',
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_openrouter("prompt", None, 0.1, 1024):
                tokens.append(token)

        assert "after done" not in tokens
        assert tokens == ["token"]

    @pytest.mark.asyncio
    async def test_skips_non_data_lines(self):
        """Lines that don't start with 'data: ' should be ignored."""
        client = _make_client(mode="remote", api_key="sk-test")
        lines = [
            b": keep-alive\n",
            b"\n",
            b'data: {"choices":[{"delta":{"content":"ok"}}]}\n',
            b"data: [DONE]\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_openrouter("prompt", None, 0.1, 1024):
                tokens.append(token)

        assert tokens == ["ok"]

    @pytest.mark.asyncio
    async def test_skips_empty_content_deltas(self):
        """Deltas with empty content should not yield tokens."""
        client = _make_client(mode="remote", api_key="sk-test")
        lines = [
            b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n',
            b'data: {"choices":[{"delta":{"content":""}}]}\n',
            b'data: {"choices":[{"delta":{"content":"real"}}]}\n',
            b"data: [DONE]\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_openrouter("prompt", None, 0.1, 1024):
                tokens.append(token)

        assert tokens == ["real"]

    @pytest.mark.asyncio
    async def test_skips_invalid_json(self):
        """Malformed JSON in SSE data should be skipped."""
        client = _make_client(mode="remote", api_key="sk-test")
        lines = [
            b"data: {invalid json}\n",
            b'data: {"choices":[{"delta":{"content":"valid"}}]}\n',
            b"data: [DONE]\n",
        ]
        mock_response = _mock_aiohttp_response(status=200, content_lines=lines)
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            tokens = []
            async for token in client._stream_openrouter("prompt", None, 0.1, 1024):
                tokens.append(token)

        assert tokens == ["valid"]

    @pytest.mark.asyncio
    async def test_missing_api_key_names_the_setting(self):
        """An empty key raises a configuration error naming the key before any HTTP call."""
        client = _make_client(mode="remote", api_key="")
        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(LLMNotConfiguredError, match=r"^OPENROUTER_API_KEY is not set$"):
                async for _ in client._stream_openrouter("prompt", None, 0.1, 1024):
                    pass  # pragma: no cover

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_error_status_raises_generation_error(self):
        """Non-200 status should raise LLMGenerationError.

        The message names the configured host, not "OpenRouter", and leaves the provider's
        reply to the log (#353).
        """
        client = _make_client(mode="remote", api_key="sk-test")
        mock_response = _mock_aiohttp_response(status=503, text_data="Service Unavailable")
        mock_session = _mock_aiohttp_session(mock_response)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(
                LLMGenerationError, match=r"^LLM provider openrouter\.ai error \(503\)$"
            ):
                async for _ in client._stream_openrouter("prompt", None, 0.1, 1024):
                    pass  # pragma: no cover

    @pytest.mark.asyncio
    async def test_connection_error_raises_llm_connection_error(self):
        """aiohttp.ClientError should be wrapped in LLMConnectionError."""
        client = _make_client(mode="remote", api_key="sk-test")

        mock_session = AsyncMock()
        mock_session.post = MagicMock(side_effect=aiohttp.ClientError("DNS failure"))
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=False)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            with pytest.raises(LLMConnectionError, match="OpenRouter connection failed"):
                async for _ in client._stream_openrouter("prompt", None, 0.1, 1024):
                    pass  # pragma: no cover


# ===========================================================================
# 8. answer_question
# ===========================================================================


@pytest.mark.unit
class TestAnswerQuestion:
    """Tests for the high-level answer_question method."""

    @pytest.mark.asyncio
    async def test_returns_expected_dict(self):
        """answer_question returns answer, question, model, provider, fallback and mode."""
        client = _make_client(mode="local", model_name="test-model")

        with patch.object(client, "generate_result", new_callable=AsyncMock) as mock_gen:
            mock_gen.return_value = LLMResult(
                text="The answer is 42.", provider="local", model="test-model"
            )

            result = await client.answer_question(
                question="What is the answer?",
                context=["Context chunk 1", "Context chunk 2"],
                attribution="CC BY 4.0",
            )

        assert result["answer"] == "The answer is 42."
        assert result["question"] == "What is the answer?"
        assert result["model"] == "test-model"
        assert result["provider"] == "local"
        assert result["fallback"] is False
        assert result["mode"] == "local"

    @pytest.mark.asyncio
    async def test_reports_fallback_model(self):
        """When hybrid falls back, 'model' is the OpenRouter model that answered."""
        client = _make_client(mode="hybrid")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.side_effect = LLMConnectionError("connection refused")
            mock_remote.return_value = "remote answer"

            result = await client.answer_question(
                question="Q?", context=["chunk"], attribution="attr"
            )

        assert result["answer"] == "remote answer"
        assert result["model"] == REMOTE_MODEL
        assert result["provider"] == "remote"
        assert result["fallback"] is True
        assert result["mode"] == "hybrid"

    @pytest.mark.asyncio
    async def test_calls_generate_with_built_prompts(self):
        """answer_question should pass the built prompts to generate_result."""
        client = _make_client(mode="local")

        with patch.object(client, "generate_result", new_callable=AsyncMock) as mock_gen:
            mock_gen.return_value = LLMResult(text="answer", provider="local", model="test-model")

            await client.answer_question(
                question="Q?",
                context=["chunk"],
                attribution="attr",
            )

        call_kwargs = mock_gen.call_args[1]
        assert "Q?" in call_kwargs["prompt"]
        assert "chunk" in call_kwargs["prompt"]
        assert "attr" in call_kwargs["prompt"]
        assert call_kwargs["system_prompt"] is not None
        assert call_kwargs["temperature"] == 0.1

    @pytest.mark.asyncio
    async def test_custom_system_prompt_forwarded(self):
        """Custom system_prompt should override the default."""
        client = _make_client(mode="local")

        with patch.object(client, "generate_result", new_callable=AsyncMock) as mock_gen:
            mock_gen.return_value = LLMResult(text="answer", provider="local", model="test-model")

            await client.answer_question(
                question="Q?",
                context=["chunk"],
                attribution="attr",
                system_prompt="You are a math tutor.",
            )

        call_kwargs = mock_gen.call_args[1]
        assert call_kwargs["system_prompt"] == "You are a math tutor."

    @pytest.mark.asyncio
    async def test_custom_context_label(self):
        """Custom context_label should appear in the user prompt."""
        client = _make_client(mode="local")

        with patch.object(client, "generate_result", new_callable=AsyncMock) as mock_gen:
            mock_gen.return_value = LLMResult(text="answer", provider="local", model="test-model")

            await client.answer_question(
                question="Q?",
                context=["chunk"],
                attribution="attr",
                context_label="Context from US History",
            )

        call_kwargs = mock_gen.call_args[1]
        assert "Context from US History" in call_kwargs["prompt"]

    @pytest.mark.asyncio
    async def test_answer_question_stream_yields_tokens(self):
        """answer_question_stream should yield tokens from generate_stream."""
        client = _make_client(mode="local")

        async def mock_stream(**kwargs):
            yield "Hello"
            yield " World"

        with patch.object(client, "generate_stream", side_effect=mock_stream):
            tokens = []
            async for token in client.answer_question_stream(
                question="Q?",
                context=["chunk"],
                attribution="attr",
            ):
                tokens.append(token)

        assert tokens == ["Hello", " World"]

    @pytest.mark.asyncio
    async def test_answer_question_stream_forwards_stream_info(self):
        client = _make_client(mode="local")
        info = LLMStreamInfo()

        with patch.object(client, "_stream_ollama", side_effect=_token_stream("Hi")):
            tokens = [
                t
                async for t in client.answer_question_stream(
                    question="Q?", context=["chunk"], attribution="attr", stream_info=info
                )
            ]

        assert tokens == ["Hi"]
        assert (info.provider, info.model, info.fallback) == ("local", "test-model", False)


# ===========================================================================
# 9. Ollama payload shape
# ===========================================================================


def _posted_payload(mock_session) -> dict:
    return mock_session.post.call_args[1]["json"]


@pytest.mark.unit
class TestOllamaPayload:
    """temperature and num_predict must be sent inside Ollama's `options`."""

    @pytest.mark.asyncio
    async def test_generate_sends_options(self):
        client = _make_client(mode="local")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=200, json_data={"response": "ok"})
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client._generate_ollama("prompt", "system", 0.5, 256)

        payload = _posted_payload(mock_session)
        assert payload["options"] == {"temperature": 0.5, "num_predict": 256}
        assert "temperature" not in payload
        assert "max_tokens" not in payload
        assert payload["model"] == "test-model"

    @pytest.mark.asyncio
    async def test_stream_sends_options(self):
        client = _make_client(mode="local")
        lines = [json.dumps({"response": "", "done": True}).encode() + b"\n"]
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=200, content_lines=lines)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            _ = [t async for t in client._stream_ollama("prompt", None, 0.2, 64)]

        payload = _posted_payload(mock_session)
        assert payload["options"] == {"temperature": 0.2, "num_predict": 64}
        assert payload["stream"] is True
        assert "temperature" not in payload

    @pytest.mark.asyncio
    async def test_generate_forwards_max_tokens_as_num_predict(self):
        """The quiz generator's 2048-token cap reaches Ollama."""
        client = _make_client(mode="local")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=200, json_data={"response": "ok"})
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client.generate("prompt", temperature=0.3, max_tokens=2048)

        assert _posted_payload(mock_session)["options"] == {
            "temperature": 0.3,
            "num_predict": 2048,
        }

    @pytest.mark.asyncio
    async def test_generate_defaults(self, llm_settings):
        llm_settings.llm_temperature = 0.15
        client = _make_client(mode="local")
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=200, json_data={"response": "ok"})
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await client.generate("prompt")

        assert _posted_payload(mock_session)["options"] == {
            "temperature": 0.15,
            "num_predict": 1024,
        }


# ===========================================================================
# 10. PRIVACY_LOCAL_ONLY guard
# ===========================================================================


@pytest.mark.unit
class TestPrivacyGuard:
    """While PRIVACY_LOCAL_ONLY is on, no request may ever reach OpenRouter."""

    @pytest.fixture(autouse=True)
    def _privacy_on(self, llm_settings):
        llm_settings.privacy_local_only = True

    def test_error_is_an_llm_generation_error(self):
        # Existing handlers map LLMGenerationError to 503
        assert issubclass(RemoteLLMDisabledError, LLMGenerationError)

    @pytest.mark.asyncio
    async def test_remote_generate_refused_without_network(self):
        client = _make_client(mode="remote", api_key="sk-test")

        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(RemoteLLMDisabledError, match="PRIVACY_LOCAL_ONLY"):
                await client.generate("prompt")

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_remote_stream_refused_without_network(self):
        client = _make_client(mode="remote", api_key="sk-test")

        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(RemoteLLMDisabledError):
                async for _ in client.generate_stream("prompt"):
                    pass  # pragma: no cover

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_direct_openrouter_calls_refused(self):
        client = _make_client(mode="remote", api_key="sk-test")

        with patch("aiohttp.ClientSession") as session_cls:
            with pytest.raises(RemoteLLMDisabledError):
                await client._generate_openrouter("prompt", None, 0.1, 64)
            with pytest.raises(RemoteLLMDisabledError):
                async for _ in client._stream_openrouter("prompt", None, 0.1, 64):
                    pass  # pragma: no cover

        session_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_hybrid_does_not_fall_back(self):
        client = _make_client(mode="hybrid", api_key="sk-test")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.side_effect = LLMConnectionError("connection refused")
            with pytest.raises(LLMConnectionError, match="connection refused"):
                await client.generate("prompt")

        mock_remote.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_hybrid_stream_does_not_fall_back(self):
        client = _make_client(mode="hybrid", api_key="sk-test")
        remote_stream = MagicMock(side_effect=_token_stream("remote"))

        with (
            patch.object(
                client,
                "_stream_ollama",
                side_effect=_failing_stream(LLMGenerationError("model error")),
            ),
            patch.object(client, "_stream_openrouter", remote_stream),
        ):
            with pytest.raises(LLMGenerationError, match="model error"):
                async for _ in client.generate_stream("prompt"):
                    pass  # pragma: no cover

        remote_stream.assert_not_called()

    @pytest.mark.asyncio
    async def test_local_mode_still_works(self):
        client = _make_client(mode="local")

        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local:
            mock_local.return_value = "local answer"
            result = await client.generate_result("prompt")

        assert result == LLMResult(text="local answer", provider="local", model="test-model")


# ===========================================================================
# 11. Provider / model reporting
# ===========================================================================


@pytest.mark.unit
class TestProviderReporting:
    """generate_result and stream_info report the provider and model that answered."""

    @pytest.mark.asyncio
    async def test_local(self):
        client = _make_client(mode="local", model_name="llama-local")

        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local:
            mock_local.return_value = "answer"
            result = await client.generate_result("prompt")

        assert result == LLMResult(text="answer", provider="local", model="llama-local")

    @pytest.mark.asyncio
    async def test_remote(self):
        client = _make_client(mode="remote", model_name=None)

        with patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote:
            mock_remote.return_value = "answer"
            result = await client.generate_result("prompt")

        assert result == LLMResult(text="answer", provider="remote", model=REMOTE_MODEL)

    @pytest.mark.asyncio
    async def test_remote_payload_uses_reported_model(self):
        client = _make_client(mode="remote", model_name="anthropic/some-model")
        json_data = {"choices": [{"message": {"content": "ok"}}]}
        mock_session = _mock_aiohttp_session(
            _mock_aiohttp_response(status=200, json_data=json_data)
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await client.generate_result("prompt")

        assert _posted_payload(mock_session)["model"] == "anthropic/some-model"
        assert result.model == "anthropic/some-model"

    @pytest.mark.asyncio
    async def test_hybrid_fallback(self):
        client = _make_client(mode="hybrid")

        with (
            patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local,
            patch.object(client, "_generate_openrouter", new_callable=AsyncMock) as mock_remote,
        ):
            mock_local.side_effect = LLMGenerationError("model not loaded")
            mock_remote.return_value = "answer"
            result = await client.generate_result("prompt")

        assert result == LLMResult(
            text="answer", provider="remote", model=REMOTE_MODEL, fallback=True
        )

    @pytest.mark.asyncio
    async def test_hybrid_local_success_is_not_a_fallback(self):
        client = _make_client(mode="hybrid")

        with patch.object(client, "_generate_ollama", new_callable=AsyncMock) as mock_local:
            mock_local.return_value = "answer"
            result = await client.generate_result("prompt")

        assert (result.provider, result.model, result.fallback) == ("local", "test-model", False)

    @pytest.mark.asyncio
    async def test_stream_info_remote(self):
        client = _make_client(mode="remote", model_name=None)
        info = LLMStreamInfo()

        with patch.object(client, "_stream_openrouter", side_effect=_token_stream("a")):
            _ = [t async for t in client.generate_stream("prompt", stream_info=info)]

        assert (info.provider, info.model, info.fallback) == ("remote", REMOTE_MODEL, False)

    @pytest.mark.asyncio
    async def test_stream_info_hybrid_fallback(self):
        client = _make_client(mode="hybrid")
        info = LLMStreamInfo()

        with (
            patch.object(
                client, "_stream_ollama", side_effect=_failing_stream(LLMConnectionError("down"))
            ),
            patch.object(client, "_stream_openrouter", side_effect=_token_stream("remote")),
        ):
            tokens = [t async for t in client.generate_stream("prompt", stream_info=info)]

        assert tokens == ["remote"]
        assert (info.provider, info.model, info.fallback) == ("remote", REMOTE_MODEL, True)

    @pytest.mark.asyncio
    async def test_stream_does_not_fall_back_after_partial_output(self):
        """Falling back mid-answer would mix two models' output in one response."""
        client = _make_client(mode="hybrid")
        remote_stream = MagicMock(side_effect=_token_stream("remote"))

        with (
            patch.object(
                client,
                "_stream_ollama",
                side_effect=_failing_stream(LLMConnectionError("dropped"), ("partial",)),
            ),
            patch.object(client, "_stream_openrouter", remote_stream),
        ):
            tokens = []
            with pytest.raises(LLMConnectionError, match="dropped"):
                async for token in client.generate_stream("prompt"):
                    tokens.append(token)

        assert tokens == ["partial"]
        remote_stream.assert_not_called()


# ===========================================================================
# 12. _build_answer_prompts
# ===========================================================================


@pytest.mark.unit
class TestBuildPrompts:
    """Tests for _build_answer_prompts."""

    def test_default_system_prompt(self):
        """Without custom system_prompt, should use the expert tutor default."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="What is GDP?",
            context=["GDP is gross domestic product."],
            attribution="OpenStax CC BY 4.0",
        )

        assert "expert tutor" in result["system_prompt"]
        assert "ONLY the provided" in result["system_prompt"]
        assert "attribution" in result["system_prompt"].lower()

    def test_custom_system_prompt(self):
        """Custom system_prompt should replace the default entirely."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["chunk"],
            attribution="attr",
            system_prompt="You are a pirate.",
        )

        assert result["system_prompt"] == "You are a pirate."

    def test_context_formatting(self):
        """Context chunks should be numbered with [1], [2], etc."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["First chunk", "Second chunk", "Third chunk"],
            attribution="attr",
        )

        user_prompt = result["user_prompt"]
        assert "[1] First chunk" in user_prompt
        assert "[2] Second chunk" in user_prompt
        assert "[3] Third chunk" in user_prompt

    def test_attribution_in_user_prompt(self):
        """Attribution text should appear in the user prompt."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["chunk"],
            attribution="Licensed under CC BY 4.0",
        )

        assert "Licensed under CC BY 4.0" in result["user_prompt"]

    def test_question_in_user_prompt(self):
        """The question should appear in the user prompt."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="What causes inflation?",
            context=["chunk"],
            attribution="attr",
        )

        assert "What causes inflation?" in result["user_prompt"]

    def test_default_context_label(self):
        """Default context_label should be 'Context from textbook'."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["chunk"],
            attribution="attr",
        )

        assert "Context from textbook" in result["user_prompt"]

    def test_custom_context_label(self):
        """Custom context_label should replace the default."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["chunk"],
            attribution="attr",
            context_label="Context from Economics",
        )

        assert "Context from Economics" in result["user_prompt"]
        assert "Context from textbook" not in result["user_prompt"]

    def test_returns_dict_with_both_keys(self):
        """Should return a dict with exactly 'system_prompt' and 'user_prompt'."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=["chunk"],
            attribution="attr",
        )

        assert set(result.keys()) == {"system_prompt", "user_prompt"}

    def test_empty_context_list(self):
        """Empty context list should produce a user prompt with no numbered items."""
        client = _make_client()
        result = client._build_answer_prompts(
            question="Q?",
            context=[],
            attribution="attr",
        )

        assert "[1]" not in result["user_prompt"]
        assert "Q?" in result["user_prompt"]


# ===========================================================================
# Timeouts: a model that does not answer in time is an LLM failure (503), not a 500
# ===========================================================================


def _timing_out_session() -> AsyncMock:
    """A ClientSession whose post() times out, as aiohttp's total timeout does."""
    session = AsyncMock()
    session.post = MagicMock(side_effect=TimeoutError())
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    return session


@pytest.mark.unit
class TestTimeouts:
    """aiohttp raises TimeoutError (not ClientError) when the total timeout elapses; it must map to
    an LLM error so /ask answers 503 and hybrid mode can fall back, and it is not retried."""

    @pytest.mark.asyncio
    async def test_ollama_generate_timeout(self):
        client = _make_client(mode="local")
        with patch("aiohttp.ClientSession", return_value=_timing_out_session()) as session_cls:
            with pytest.raises(LLMTimeoutError, match="Ollama did not answer within"):
                await client._generate_ollama("prompt", None, 0.1)
        assert session_cls.call_count == 1  # not retried

    @pytest.mark.asyncio
    async def test_ollama_stream_timeout(self):
        client = _make_client(mode="local")
        with patch("aiohttp.ClientSession", return_value=_timing_out_session()):
            with pytest.raises(LLMTimeoutError, match="Ollama did not answer within"):
                async for _ in client._stream_ollama("prompt", None, 0.1):
                    pass  # pragma: no cover

    @pytest.mark.asyncio
    async def test_openrouter_generate_timeout(self):
        client = _make_client(mode="remote", api_key="sk-test")
        with patch("aiohttp.ClientSession", return_value=_timing_out_session()) as session_cls:
            with pytest.raises(LLMTimeoutError, match="hosted model did not answer within"):
                await client._generate_openrouter("prompt", None, 0.1, 1024)
        assert session_cls.call_count == 1

    @pytest.mark.asyncio
    async def test_openrouter_stream_timeout(self):
        client = _make_client(mode="remote", api_key="sk-test")
        with patch("aiohttp.ClientSession", return_value=_timing_out_session()):
            with pytest.raises(LLMTimeoutError, match="hosted model did not answer within"):
                async for _ in client._stream_openrouter("prompt", None, 0.1, 1024):
                    pass  # pragma: no cover

    def test_timeout_is_an_llm_generation_error(self):
        """Routes map LLMGenerationError to 503; a timeout must not fall through to 500."""
        assert issubclass(LLMTimeoutError, LLMGenerationError)
