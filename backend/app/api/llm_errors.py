"""
The HTTP error for a failed LLM call, shared by every route that calls the model (#353).

Two LLM failures are configuration errors, and the response says which setting to fix:

- a hosted model called without ``OPENROUTER_API_KEY`` or ``OPENROUTER_MODEL``
  (``LLMNotConfiguredError``; nothing is sent, and readiness already shows it);
- a hosted provider that rejects the configured key, account or model
  (``LLMProviderRejectedError``). Readiness reports it at once unless it was a 403, which
  can come from the content of one request (see
  ``LLMProviderRejectedError.holds_for_every_call``). A 403 from the provider's moderation
  says that this request was refused.

Any other LLM failure keeps its route's "temporarily unavailable" message. All are 503,
never 401 or 403: the frontend reads those as the app's own API key
(``frontend/lib/api-errors.ts``).
"""

from fastapi import HTTPException, status

from backend.app.core.exceptions import LLMNotConfiguredError, LLMProviderRejectedError
from backend.app.nlp.llm_probe import record_rejection

LLM_UNAVAILABLE_DETAIL = "LLM service temporarily unavailable"


def llm_error_detail(error: BaseException) -> str | None:
    """The public message of a missing setting or a provider rejection; None for others.

    A rejection is also recorded for readiness (``record_rejection`` keeps only one that
    holds for every call, not a 403).
    """
    if isinstance(error, LLMNotConfiguredError):
        return str(error)
    if not isinstance(error, LLMProviderRejectedError):
        return None
    record_rejection(error)
    return str(error)


def llm_unavailable(error: BaseException, detail: str = LLM_UNAVAILABLE_DETAIL) -> HTTPException:
    """A 503 for a failed LLM call: the setting to fix when there is one, else ``detail``."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=llm_error_detail(error) or detail,
    )
