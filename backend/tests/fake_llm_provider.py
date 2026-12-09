"""
A fake hosted LLM provider for tests of LLM_MODE=remote (#353).

``use_hosted_llm(monkeypatch)`` (the ``hosted_llm`` fixture in conftest.py) configures the
global settings for a hosted model and routes every ``aiohttp.ClientSession`` to a
``FakeLLMProvider``, so real calls and the readiness check run their own code against
it and nothing leaves the process.
"""

import asyncio
import json
from typing import Any

import aiohttp
import pytest

HOSTED_LLM_KEY = "sk-test-hosted-key-0001"
HOSTED_LLM_MODEL = "example/hosted-test-model"
HOSTED_LLM_BASE_URL = "https://llm.example.test/v1"
HOSTED_LLM_HOST = "llm.example.test"


class FakeLLMProvider:
    """A hosted chat-completions endpoint behind ``aiohttp.ClientSession``.

    Set ``status`` and ``reply`` for its answer, or ``error`` to make ``post`` raise, and
    ``delay`` (seconds) to make the answer wait. ``requests`` records every request: ``url``
    plus the keyword arguments of ``post``.
    """

    def __init__(self) -> None:
        self.status = 200
        self.reply = json.dumps({"choices": [{"message": {"content": "OK"}}]})
        self.error: BaseException | None = None
        self.delay = 0.0
        self.requests: list[dict[str, Any]] = []

    def session(self, *args: Any, **kwargs: Any) -> "_FakeSession":
        return _FakeSession(self)


class _FakeResponse:
    def __init__(self, provider: FakeLLMProvider) -> None:
        self.status = provider.status
        self._reply = provider.reply
        self._delay = provider.delay

    async def __aenter__(self) -> "_FakeResponse":
        await asyncio.sleep(self._delay)  # always yields to the event loop, like a real call
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    async def text(self) -> str:
        return self._reply

    async def json(self) -> Any:
        return json.loads(self._reply)


class _FakeSession:
    def __init__(self, provider: FakeLLMProvider) -> None:
        self._provider = provider

    async def __aenter__(self) -> "_FakeSession":
        return self

    async def __aexit__(self, *exc_info: object) -> bool:
        return False

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self._provider.requests.append({"url": url, **kwargs})
        if self._provider.error is not None:
            raise self._provider.error
        return _FakeResponse(self._provider)


def use_hosted_llm(monkeypatch: pytest.MonkeyPatch) -> FakeLLMProvider:
    """Configure LLM_MODE=remote with a key and a model, answered by a new fake provider.

    Sets the global settings for a hosted model (PRIVACY_LOCAL_ONLY=false), makes
    ``get_llm_client()`` build a fresh client for them and routes every
    ``aiohttp.ClientSession`` to the returned provider.
    """
    from backend.app.core.settings import settings
    from backend.app.nlp import llm_client

    for name, value in {
        "llm_mode": "remote",
        "privacy_local_only": False,
        "openrouter_api_key": HOSTED_LLM_KEY,
        "openrouter_model": HOSTED_LLM_MODEL,
        "openrouter_base_url": HOSTED_LLM_BASE_URL,
        "openrouter_send_temperature": True,
        "openrouter_verify_ssl": True,
        "llm_retry_attempts": 1,
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(llm_client, "_llm_client", None)
    provider = FakeLLMProvider()
    monkeypatch.setattr(aiohttp, "ClientSession", provider.session)
    return provider
