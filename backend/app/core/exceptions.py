"""
Custom exceptions and error-response helpers for the Adaptive Knowledge Graph application.
"""

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from fastapi.exceptions import RequestValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

_REDACTED = "[REDACTED]"
_MAX_SAFE_MESSAGE_CHARS = 160
# Only the start of a message is ever shown; bounding the scanned text also keeps the
# regexes below linear-time on pathological inputs.
_MAX_SCANNED_CHARS = 2000
_MAX_VALIDATION_MESSAGE_CHARS = 200

# Applied in order. Whole URIs go first, so the credentials, hosts and paths inside them
# are replaced in one piece before the narrower patterns run.
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # URIs and DSNs: bolt://, neo4j+s://, http(s)://, postgresql://user:pass@host/db, ...
    (re.compile(r"\b[a-z][a-z0-9+.\-]*://[^\s'\"<>]*", re.IGNORECASE), _REDACTED),
    # user:password@host without a scheme
    (re.compile(r"[^\s'\"<>@/:()]+:[^\s'\"<>@]*@[^\s'\"<>,;()]+"), _REDACTED),
    # key=value / key: value secrets, including auth=(user, password) tuples. Not anchored
    # to a word start, so prefixed names (NEO4J_PASSWORD=, OPENROUTER_API_KEY=,
    # db_password:) match too, and the value runs to the next whitespace.
    (
        re.compile(
            r"(api[_-]?key|token|password|passwd|pwd|secret|user(?:name)?|auth)"
            r"([\"']?\s*[=:]\s*[\"']?)(\([^)]*\)|\S+)",
            re.IGNORECASE,
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"(bearer\s+)[a-z0-9._~+/\-]+=*", re.IGNORECASE), r"\1" + _REDACTED),
    (re.compile(r"sk-[a-z0-9._\-]+", re.IGNORECASE), _REDACTED),
    # Absolute file-system paths (POSIX and Windows)
    (re.compile(r"(?<![\w.:/])/(?:[\w.\-]+/)+[\w.\-]*"), _REDACTED),
    (re.compile(r"\b[a-z]:\\[^\s'\"<>]*", re.IGNORECASE), _REDACTED),
    # IPv6 (loose: two or more colons between hex groups, optional brackets, zone and port)
    (
        re.compile(
            r"(?<![\w:.])\[?(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?:%\w+)?\]?(?::\d{1,5})?(?![\w:])",
            re.IGNORECASE,
        ),
        _REDACTED,
    ),
    # IPv4, optionally with a port
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b"), _REDACTED),
    # host:port
    (
        re.compile(
            r"\b[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)*:\d{2,5}\b",
            re.IGNORECASE,
        ),
        _REDACTED,
    ),
    # Dotted host names (anything shaped like one: over-redaction is acceptable here)
    (
        re.compile(r"\b(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9\-]{1,62}\b", re.I),
        _REDACTED,
    ),
    (re.compile(r"\blocalhost\b", re.IGNORECASE), _REDACTED),
)


def safe_error_message(error: Exception | str, fallback: str = "Service unavailable") -> str:
    """Return a bounded, single-line error message that is safe to show to API clients.

    Secrets (``key=value`` pairs, bearer tokens, ``sk-`` keys), URIs and DSNs, host names,
    IP addresses and absolute paths are replaced with ``[REDACTED]``. Callers should log
    the original error for operators; this is only for response bodies such as the
    unauthenticated ``/health/ready`` and ``/api/v1/demo/status``.
    """
    message = str(error)
    if len(message) > _MAX_SCANNED_CHARS:
        head = message[:_MAX_SCANNED_CHARS]
        if not message[_MAX_SCANNED_CHARS].isspace():
            # The bound cuts a token in half: drop its start, so no partial secret survives.
            head = re.sub(r"\S+\Z", "", head)
        message = head

    for pattern, replacement in _REDACTIONS:
        message = pattern.sub(replacement, message)

    message = " ".join(message.split())
    return message[:_MAX_SAFE_MESSAGE_CHARS] if message else fallback


def public_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    """Reduce pydantic validation errors to their ``loc``, ``msg`` and ``type``.

    FastAPI's default 422 body also carries ``input`` and ``ctx``: the submitted value is
    echoed back in full (a 1 MB field came back as 1 MB) and ``ctx`` can hold internal
    objects.
    """
    public: list[dict[str, Any]] = []
    for error in errors:
        # Route code may raise RequestValidationError itself, with hand-built entries.
        if not isinstance(error, Mapping):
            error = {"msg": str(error), "type": "value_error"}
        loc = [part if isinstance(part, str | int) else str(part) for part in error.get("loc", ())]
        public.append(
            {
                "loc": loc,
                "msg": str(error.get("msg", ""))[:_MAX_VALIDATION_MESSAGE_CHARS],
                "type": str(error.get("type", "")),
            }
        )
    return public


async def request_validation_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """422 response for invalid requests that never echoes the submitted input."""
    errors = exc.errors() if isinstance(exc, RequestValidationError) else []
    return JSONResponse(status_code=422, content={"detail": public_validation_errors(errors)})


class AdaptiveKGException(Exception):
    """Base exception for the application."""

    pass


class ConfigurationError(AdaptiveKGException):
    """The settings are unsafe for the selected APP_ENV, so the app refuses to start."""

    pass


class Neo4jConnectionError(AdaptiveKGException):
    """Failed to connect to Neo4j."""

    pass


class Neo4jQueryError(AdaptiveKGException):
    """Failed to execute Neo4j query."""

    pass


class OpenSearchConnectionError(AdaptiveKGException):
    """Failed to connect to OpenSearch."""

    pass


class OpenSearchQueryError(AdaptiveKGException):
    """Failed to execute OpenSearch query."""

    pass


class LLMGenerationError(AdaptiveKGException):
    """LLM failed to generate response."""

    pass


class LLMConnectionError(AdaptiveKGException):
    """Failed to connect to LLM service."""

    pass


class LLMTimeoutError(LLMGenerationError):
    """The model did not answer within LLM_TIMEOUT or LLM_STREAM_TIMEOUT (not retried)."""

    pass


class LLMNotConfiguredError(LLMGenerationError):
    """A hosted model was called without OPENROUTER_API_KEY or OPENROUTER_MODEL (#353).

    A configuration error, not a transient one, and no request is sent. ``str()`` is a
    public message that names the missing setting.
    """

    pass


# Hosted-provider statuses that mean the configured key, account or model cannot be used:
# retrying does not help until a setting changes (#353).
PROVIDER_REJECTION_STATUSES = frozenset({401, 402, 403, 404})

# What a provider rejected: the key (401), the account's credits (402), access with the key
# to the model (403), the model (404, or a 400 naming an unknown model) or, for a 403 whose
# reply carries moderation metadata, this request's content.
ProviderRejection = Literal["key", "credits", "access", "model", "request"]
_REJECTION_BY_STATUS: dict[int, ProviderRejection] = {
    401: "key",
    402: "credits",
    403: "access",
    404: "model",
}

# Public messages: they name the setting to fix, never its value or the provider's reply.
_PROVIDER_REJECTION_MESSAGES: dict[ProviderRejection, str] = {
    "key": "The LLM provider rejected the API key (HTTP {status}); check OPENROUTER_API_KEY",
    "credits": (
        "The LLM provider account does not have enough credits (HTTP {status}); add credits "
        "or set another OPENROUTER_API_KEY"
    ),
    "access": (
        "The LLM provider refused the configured key or model (HTTP {status}); check "
        "OPENROUTER_API_KEY and OPENROUTER_MODEL"
    ),
    "model": (
        "The LLM provider does not know the configured model (HTTP {status}); check "
        "OPENROUTER_MODEL and OPENROUTER_BASE_URL"
    ),
    "request": "The LLM provider's moderation refused this request (HTTP {status})",
}

# A provider's error reply is logged, cut to this length: a proxy's HTML error page can be
# large.
MAX_LOGGED_PROVIDER_REPLY_CHARS = 500

# OpenRouter (the default OPENROUTER_BASE_URL) answers a model ID it does not have with
# HTTP 400 and "<id> is not a valid model ID"; other OpenAI-compatible providers use these
# codes, or say that the model does not exist.
_UNKNOWN_MODEL_CODES = frozenset({"invalid_model", "model_not_found"})
_UNKNOWN_MODEL_MESSAGE = re.compile(
    r"not a valid model id|\bmodel\b.{0,200}?\b(?:does )?not exist", re.IGNORECASE | re.DOTALL
)


class LLMProviderRejectedError(LLMGenerationError):
    """The hosted LLM provider rejected the configured key, account or model.

    A configuration error (HTTP 401, 402, 403 or 404 from the provider, or a 400 naming an
    unknown model), not a transient one. The exception is ``reason="request"``: a 403 whose
    reply says moderation flagged the request's content. ``str()`` is a public message that
    names the setting to fix and never its value; the provider's reply is only logged, with
    ``host``.
    """

    def __init__(self, status: int, host: str, reason: ProviderRejection | None = None):
        self.status = status
        self.host = host
        self.reason: ProviderRejection = reason or _REJECTION_BY_STATUS.get(status, "request")
        super().__init__(_PROVIDER_REJECTION_MESSAGES[self.reason].format(status=status))

    @property
    def holds_for_every_call(self) -> bool:
        """Whether every call is refused this way, whatever it asks: 401, 402 and the model.

        Only such a rejection seen on a real call may set readiness. A 403 may not:
        OpenRouter also answers 403 when moderation flags one request's content, so only
        the readiness check's own fixed request decides that the key or the model is refused.
        A 402 holds for every call of the size real calls ask for, but OpenRouter also sends
        it when the remaining credit cannot cover one request's ``max_tokens``, so a smaller
        request (such as the readiness check's) may still pass.
        """
        return self.reason in ("key", "credits", "model")


def loggable_provider_reply(reply: str) -> str:
    """A hosted provider's error reply as it is logged: cut to 500 characters."""
    return reply[:MAX_LOGGED_PROVIDER_REPLY_CHARS]


def _provider_error_object(reply: object) -> Mapping[str, Any]:
    """The ``error`` object of an OpenAI-compatible error reply; empty when there is none.

    ``reply`` is the raw body, or a parsed one (the openai client hands over the ``error``
    object itself).
    """
    if isinstance(reply, str):
        try:
            reply = json.loads(reply)
        except ValueError:
            return {}
    if isinstance(reply, Mapping):
        error = reply.get("error", reply)
        if isinstance(error, Mapping):
            return error
        if isinstance(error, str):
            return {"message": error}
    return {}


def names_unknown_model(reply: object) -> bool:
    """Whether a provider's error reply says that the configured model does not exist."""
    error = _provider_error_object(reply)
    if str(error.get("code")) in _UNKNOWN_MODEL_CODES:
        return True
    message = error.get("message")
    return isinstance(message, str) and bool(
        _UNKNOWN_MODEL_MESSAGE.search(message[:_MAX_SCANNED_CHARS])
    )


def flags_request_content(reply: object) -> bool:
    """Whether a provider's 403 reply blames the request's content, not the key.

    OpenRouter puts ``reasons`` and ``flagged_input`` in ``error.metadata`` when a moderated
    model's input was flagged.
    """
    metadata = _provider_error_object(reply).get("metadata")
    return isinstance(metadata, Mapping) and bool({"reasons", "flagged_input"} & metadata.keys())


def provider_rejection(status: int, reply: object, host: str) -> LLMProviderRejectedError | None:
    """The rejection a hosted provider's error reply to a call means; None for any other.

    401, 402, 403 and 404 by status, a 400 whose reply names an unknown model, and a 403
    whose reply carries moderation metadata as ``reason="request"`` (see
    ``LLMProviderRejectedError.holds_for_every_call``). ``reply`` is the raw or parsed body.
    """
    if status == 400:
        return LLMProviderRejectedError(400, host, "model") if names_unknown_model(reply) else None
    if status == 403 and flags_request_content(reply):
        return LLMProviderRejectedError(403, host, "request")
    if status in PROVIDER_REJECTION_STATUSES:
        return LLMProviderRejectedError(status, host)
    return None


class QuizGenerationError(AdaptiveKGException):
    """Failed to generate quiz."""

    pass


class ContentNotFoundError(AdaptiveKGException):
    """No relevant content found for the query."""

    pass
