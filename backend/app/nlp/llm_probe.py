"""
Readiness check for the hosted LLM (``LLM_MODE=remote``, #353).

Readiness used to check only that a key and a model were configured, so a rejected key or an
unknown model showed as ready until the first question failed. This check sends one minimal
chat completion, built by the request builder real calls use
(``LLMClient._openrouter_request``: the same URL, headers, model and temperature setting),
and keeps the outcome for a while:

=======================================  =========  ======================================
Provider reply                           Status     Meaning
=======================================  =========  ======================================
200                                      ok         the key and the model work
401, 402, 403, 404                       error      the key, the account or the model is
                                                    unusable until a setting changes
400                                      error      the provider refused the request
                                                    itself: an unknown OPENROUTER_MODEL
                                                    (OpenRouter's answer to a model ID it
                                                    does not have), or a setting such as
                                                    the temperature
any other status, a timeout or a         degraded   the provider is busy, failing or
connection error                                    unreachable right now
=======================================  =========  ======================================

A 400 is not transient: the request has a fixed prompt and is built like every real call,
so every real call is refused the same way. A 401, 402 or unknown model seen on a real
call (``record_rejection``) sets ``error`` at once; a real call's 403 does not, because
OpenRouter also answers 403 when moderation flags one request's content. The check cannot
see an account whose credit covers its 16 tokens but not a real call's (up to 1024):
OpenRouter answers such a call 402, so readiness shows ``error`` for a minute after each
of them, then ``ok`` again once the check passes. A result is
kept for 300 s after ``ok`` and 60 s otherwise, and a lock lets concurrent checks share a
single request. So the model answers at most 12 checks an hour (a failure is checked again
after a minute), and only while something polls ``/health/ready`` or Demo Status. Without
a key or a model, or while ``PRIVACY_LOCAL_ONLY`` is on, nothing is sent. Local and hybrid
mode never use this check.

Messages and fixes name settings, never their values; the provider's reply is only logged.
"""

import asyncio
import hmac
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

import aiohttp
from loguru import logger

from backend.app.core.exceptions import (
    PROVIDER_REJECTION_STATUSES,
    LLMProviderRejectedError,
    ProviderRejection,
    loggable_provider_reply,
    names_unknown_model,
)
from backend.app.core.settings import settings
from backend.app.nlp.llm_client import (
    LLMClient,
    log_provider_rejection,
    remote_configuration_error,
)

RemoteLLMState = Literal["ok", "degraded", "error"]

PROBE_PROMPT = "Reply with the single word OK."
PROBE_MAX_TOKENS = 16
PROBE_TIMEOUT_SECONDS = 10
OK_TTL_SECONDS = 300
NOT_OK_TTL_SECONDS = 60

OK_MESSAGE = "The LLM provider accepted the configured key and model"
PRIVACY_MESSAGE = "Remote LLM calls are disabled because PRIVACY_LOCAL_ONLY=true"
BAD_REQUEST_MESSAGE = (
    "The LLM provider refused the readiness request, built like every real call (HTTP 400); "
    "check OPENROUTER_MODEL and OPENROUTER_SEND_TEMPERATURE"
)
TIMEOUT_MESSAGE = (
    f"The LLM provider did not answer the readiness check within {PROBE_TIMEOUT_SECONDS}s"
)
UNREACHABLE_MESSAGE = "The LLM provider could not be reached"
FAILED_MESSAGE = "The readiness check of the LLM provider failed"

SET_KEY_AND_MODEL_FIX = (
    "Set OPENROUTER_API_KEY and OPENROUTER_MODEL for the hosted model, then restart the API."
)
_KEY_FIX = (
    "Set an OPENROUTER_API_KEY that the provider at OPENROUTER_BASE_URL accepts, then restart "
    "the API."
)
BAD_REQUEST_FIX = (
    "Check OPENROUTER_MODEL and OPENROUTER_SEND_TEMPERATURE (the provider refused the "
    "request), then restart the API."
)
_FIXES: dict[ProviderRejection, str] = {
    "key": _KEY_FIX,
    "credits": (
        "Add credits to the hosted LLM account, or set another OPENROUTER_API_KEY and restart "
        "the API."
    ),
    "access": (
        "Set an OPENROUTER_API_KEY that may use OPENROUTER_MODEL at the provider at "
        "OPENROUTER_BASE_URL, then restart the API."
    ),
    "model": (
        "Set OPENROUTER_MODEL to a model the provider at OPENROUTER_BASE_URL offers, then "
        "restart the API."
    ),
}
RETRY_FIX = (
    "The hosted LLM provider is not answering reliably; check its status and look again in "
    "a minute."
)


@dataclass(frozen=True)
class RemoteLLMStatus:
    """Outcome of the hosted-model check.

    ``message`` says what is wrong and ``fix`` what to do about it; both name settings,
    never their values. ``latency_ms`` is set when a request was sent.
    """

    status: RemoteLLMState
    message: str
    fix: str | None = None
    latency_ms: float | None = None


def rejection_status(error: LLMProviderRejectedError) -> RemoteLLMStatus:
    """The ``error`` status for a provider rejection, with the setting to fix."""
    return RemoteLLMStatus(status="error", message=str(error), fix=_FIXES.get(error.reason))


def _unusable_configuration() -> RemoteLLMStatus | None:
    """An ``error`` when no request can or may be sent; None when the check may run."""
    missing = remote_configuration_error(settings.openrouter_api_key, settings.openrouter_model)
    if missing is not None:
        # The same message as a real call's error: "OPENROUTER_API_KEY is not set", ...
        return RemoteLLMStatus(status="error", message=str(missing), fix=SET_KEY_AND_MODEL_FIX)
    if settings.privacy_local_only:
        # Startup refuses LLM_MODE=remote with PRIVACY_LOCAL_ONLY=true; this guard keeps the
        # check from ever sending a request under the flag.
        return RemoteLLMStatus(
            status="error",
            message=PRIVACY_MESSAGE,
            fix="Set PRIVACY_LOCAL_ONLY=false for a hosted model, or LLM_MODE=local.",
        )
    return None


class _KeyedBy:
    """The API key a cached result belongs to, compared in constant time and never printed.

    The cache only needs to notice a changed key, so the key is compared, not hashed: a
    fast hash of a secret is what code scanning flags, and a digest would be no safer in
    memory than the key that settings already hold.
    """

    __slots__ = ("_key",)
    __hash__ = None  # type: ignore[assignment]  # compared only, never used as a dict key

    def __init__(self, key: str) -> None:
        self._key = key.encode("utf-8")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _KeyedBy) and hmac.compare_digest(self._key, other._key)

    def __repr__(self) -> str:
        return "_KeyedBy(<redacted>)"


def _configuration() -> tuple[object, ...]:
    """What a cached result belongs to: a result never outlives a change of these settings."""
    return (
        settings.openrouter_base_url,
        settings.openrouter_model,
        _KeyedBy(settings.openrouter_api_key),
        settings.openrouter_send_temperature,
        settings.openrouter_verify_ssl,
    )


def _classify(status: int, reply: str, host: str, latency_ms: float) -> RemoteLLMStatus:
    """Map the provider's HTTP status to a readiness status (see the module docstring)."""
    if status == 200:
        return RemoteLLMStatus(status="ok", message=OK_MESSAGE, latency_ms=latency_ms)
    rejection: LLMProviderRejectedError | None = None
    if status in PROVIDER_REJECTION_STATUSES:
        # By status alone: moderation does not flag the fixed prompt, so a 403 here refuses
        # the key or the model
        rejection = LLMProviderRejectedError(status, host)
    elif status == 400 and names_unknown_model(reply):
        rejection = LLMProviderRejectedError(status, host, "model")
    if rejection is not None:
        log_provider_rejection(rejection, reply, prefix="LLM readiness check: ")
        return replace(rejection_status(rejection), latency_ms=latency_ms)
    reply = loggable_provider_reply(reply)
    if status == 400:
        logger.error(
            "LLM readiness check: provider {} refused the request (HTTP 400): {}", host, reply
        )
        return RemoteLLMStatus(
            status="error",
            message=BAD_REQUEST_MESSAGE,
            fix=BAD_REQUEST_FIX,
            latency_ms=latency_ms,
        )
    logger.warning("LLM readiness check: provider {} answered HTTP {}: {}", host, status, reply)
    return RemoteLLMStatus(
        status="degraded",
        message=(
            f"The LLM provider answered the readiness check with HTTP {status}; answers may "
            "fail until it recovers"
        ),
        fix=RETRY_FIX,
        latency_ms=latency_ms,
    )


async def _send_probe() -> RemoteLLMStatus:
    """Send one minimal chat completion, exactly as a real call would, without retries."""
    client = LLMClient(mode="remote")
    host = client.remote_host
    url, payload, headers, ssl_param = client._openrouter_request(
        PROBE_PROMPT, None, settings.llm_temperature, PROBE_MAX_TOKENS, stream=False
    )
    start = time.perf_counter()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=PROBE_TIMEOUT_SECONDS),
                ssl=ssl_param,
            ) as response:
                status = response.status
                reply = "" if status == 200 else await response.text()
    except TimeoutError:
        logger.warning(
            "LLM readiness check: provider {} did not answer within {}s",
            host,
            PROBE_TIMEOUT_SECONDS,
        )
        return RemoteLLMStatus(status="degraded", message=TIMEOUT_MESSAGE, fix=RETRY_FIX)
    except aiohttp.ClientError as e:
        logger.warning("LLM readiness check: provider {} could not be reached: {}", host, e)
        return RemoteLLMStatus(status="degraded", message=UNREACHABLE_MESSAGE, fix=RETRY_FIX)
    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    return _classify(status, reply, host, latency_ms)


class RemoteLLMProbe:
    """Cached, single-flight readiness check of the hosted model.

    ``clock`` is a monotonic clock in seconds; tests replace it.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._result: RemoteLLMStatus | None = None
        self._config: tuple[object, ...] | None = None
        self._expires_at = 0.0
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def clear(self) -> None:
        """Forget the cached result."""
        self._result = None
        self._config = None
        self._expires_at = 0.0

    def latest(self) -> RemoteLLMStatus | None:
        """What is known without a request: a configuration problem or a fresh result."""
        return _unusable_configuration() or self._fresh()

    def record_rejection(self, error: LLMProviderRejectedError) -> None:
        """A real call was rejected: report ``error`` at once, without a request.

        Only a rejection that holds for every call (a 401, a 402 or an unknown model) is
        kept. A real call's 403 may come from the request's content (moderation), so the
        check's own fixed request decides that one.
        """
        if error.holds_for_every_call:
            self._store(rejection_status(error), _configuration())

    async def check(self) -> RemoteLLMStatus:
        """The hosted model's status, from the cache or from one request."""
        unusable = _unusable_configuration()
        if unusable is not None:
            return unusable
        cached = self._fresh()
        if cached is not None:
            return cached
        async with self._get_lock():
            cached = self._fresh()  # another check finished while this one waited
            if cached is not None:
                return cached
            config = _configuration()
            try:
                result = await _send_probe()
            except Exception:
                logger.opt(exception=True).warning("LLM readiness check failed")
                result = RemoteLLMStatus(status="degraded", message=FAILED_MESSAGE, fix=RETRY_FIX)
            self._store(result, config)
            return result

    def _fresh(self) -> RemoteLLMStatus | None:
        if (
            self._result is not None
            and self._config == _configuration()
            and self.clock() < self._expires_at
        ):
            return self._result
        return None

    def _store(self, result: RemoteLLMStatus, config: tuple[object, ...]) -> None:
        ttl = OK_TTL_SECONDS if result.status == "ok" else NOT_OK_TTL_SECONDS
        self._result = result
        self._config = config
        self._expires_at = self.clock() + ttl

    def _get_lock(self) -> asyncio.Lock:
        # One lock per event loop: an asyncio.Lock must not be shared between loops (each
        # TestClient request runs its own loop; the server runs one).
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock


# The process-wide check used by /health/ready and Demo Status.
remote_llm_probe = RemoteLLMProbe()


async def check_remote_llm() -> RemoteLLMStatus:
    """The hosted model's readiness (cached; see the module docstring)."""
    return await remote_llm_probe.check()


def record_rejection(error: LLMProviderRejectedError) -> None:
    """Report a rejection seen on a real call, so readiness shows it at once (not a 403)."""
    remote_llm_probe.record_rejection(error)
