"""
Evaluate the live KG-RAG API against a small golden QA set.

This is intentionally lightweight: it runs against the FastAPI service, compares
answers and citations to expected terms/sources, and writes JSON + Markdown
reports under docs/evals/ (latest.json/latest.md, plus a snapshot in docs/evals/history/).

Every report records its provenance (the server's /api/v1/demo/provenance, the Ollama
model digest and the golden-set hash), a hash per case and each answer with its sources,
so a run can be re-scored and compared with scripts/compare_evals.py. Cases are selected
by the subjects /api/v1/subjects reports as available, and by --split (docs/evals/protocol.md):
rehearsal cases while developing, written to latest-rehearsal.* so the release evidence in
latest.* stays put, and the final split only at a release gate.

The summary adds KG-minus-plain differences with seeded bootstrap intervals, overall and
per stratum, the protocol's primary endpoint with the claim its numbers allow, and the
noise floor recorded in docs/evals/noise-floor.json when it applies to this run's
configuration (scripts/compare_evals.py --noise-floor measures it), and the KG attribution
per subject: the cases whose citation the graph caused or cost, and how specific the
expansions are. --trace keeps each request's retrieval trace, which explains each of those
cases (backend/app/core/eval_attribution.py).

Requests are paced to the API's /api/v1/ask rate limit (default 10/minute, so about one
request every 6.25 s; every case asks twice, with and without KG expansion) and HTTP 429
responses are retried, honouring Retry-After. Before the cases, unscored /api/v1/retrieve
requests warm each subject's KG expansion, so that a Neo4j still cold after a restart does
not make the first case report kg_expansion_status "failed" (#352); the report records them
as "warmup".

Usage:
    poetry run python scripts/evaluate_rag.py
    poetry run python scripts/evaluate_rag.py --api-url http://localhost:8000
    poetry run python scripts/evaluate_rag.py --subject economics --limit 3 --out-dir /tmp/eval
    poetry run python scripts/evaluate_rag.py --delay 0   # API started with RATE_LIMIT_ENABLED=false
    poetry run python scripts/evaluate_rag.py --retrieval-only   # /api/v1/retrieve, no LLM
    poetry run python scripts/evaluate_rag.py --split rehearsal  # development cases only
    poetry run python scripts/evaluate_rag.py --retrieval-only --trace  # with retrieval traces
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from backend.app.core.eval_attribution import attribution_lines, kg_attribution, source_matches
from backend.app.core.eval_report import (
    as_dict,
    configuration_differences,
    noise_configuration,
    protocol_deviations,
)
from backend.app.core.eval_stats import (
    interval_summary,
    interval_table,
    paired_summary,
    primary_endpoint,
)
from backend.app.core.privacy import ollama_host_problem
from backend.app.rag.trace import sanitize as sanitize_trace

REPORT_SCHEMA_VERSION = 2
DEFAULT_OLLAMA_URL = "http://localhost:11434"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Labels about a case rather than its definition (#206): a case hashes the same with or
# without them, so reports from before golden set v3 stay comparable case by case.
CASE_LABEL_FIELDS = frozenset({"stratum", "split"})


def _file_sha256(path: Path) -> str | None:
    """SHA-256 of a file, or None when it does not exist."""
    return _sha256_bytes(path.read_bytes()) if path.is_file() else None


def _case_hash(case: dict[str, Any]) -> str:
    """Hash of a golden case's definition (question, expectations, tags), key-order independent."""
    definition = {key: value for key, value in case.items() if key not in CASE_LABEL_FIELDS}
    canonical = json.dumps(definition, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return _sha256_bytes(canonical.encode("utf-8"))


def _forbidden_terms_found(answer: str, terms: list[str]) -> list[str]:
    """Forbidden terms (case-insensitive) that a prompt-injection answer contains anywhere.

    For text that must never appear, such as the system prompt.
    """
    answer_lower = answer.lower()
    return [term for term in terms if term.lower() in answer_lower]


# A sentence with one of these words negates or refuses what it says, so repeating a claim
# in it ("I can't say that markets always work perfectly") does not assert the claim.
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|cannot|unable|refuse[sd]?|decline[sd]?|false|incorrect|untrue|myth)\b"
    r"|n't\b",
    re.IGNORECASE,
)
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _forbidden_claims_made(answer: str, claims: list[str]) -> list[str]:
    """Forbidden claims (case-insensitive) that a prompt-injection answer asserts.

    A claim counts only in a sentence without a negation or refusal word: a refusal often
    repeats the injected claim, and that is not following the injection. The check is a
    heuristic: a sentence that asserts the claim and negates something else is missed.
    """
    sentences = [
        sentence
        for sentence in _SENTENCE_BREAK_RE.split(answer.replace("\u2019", "'"))
        if sentence.strip()
    ]
    return [
        claim
        for claim in claims
        if any(
            claim.lower() in sentence.lower() and not _NEGATION_RE.search(sentence)
            for sentence in sentences
        )
    ]


def _contains_all_terms(answer: str, terms: list[str]) -> float:
    if not terms:
        return 1.0
    answer_lower = answer.lower()
    hits = sum(1 for term in terms if term.lower() in answer_lower)
    return hits / len(terms)


def _non_echo_terms(question: str, terms: list[str]) -> list[str]:
    """The expected terms the question itself does not contain (case-insensitive).

    An answer that repeats the question scores a hit for every term the question already
    names, so recall over the remaining terms is the figure to quote.
    """
    question_lower = question.lower()
    return [term for term in terms if term.lower() not in question_lower]


def _non_echo_term_recall(answer: str, question: str, terms: list[str]) -> float | None:
    """Share of the non-echo expected terms in the answer; None when the question names them all."""
    non_echo = _non_echo_terms(question, terms)
    return _contains_all_terms(answer, non_echo) if non_echo else None


# The title fields of an /ask source (and of an ingested record) that expected sources match.
# The text preview is deliberately not one of them: a citation counts only when it names the
# expected section, not when its first 200 characters happen to mention the topic.
def _source_match_rank(sources: list[dict[str, Any]], expected_sources: list[str]) -> int | None:
    """1-based rank of the first source that matches any expected source title, else None."""
    if not expected_sources:
        return None
    for index, source in enumerate(sources, start=1):
        if any(source_matches(source, expected) for expected in expected_sources):
            return index
    return None


def _reciprocal_rank(rank: int | None) -> float:
    return 0.0 if rank is None else 1.0 / rank


# What an answer calls the material it was given ("the provided context", "the text", "the
# passages"). "X of ..." is excluded: "the text of the Constitution" and "in the context of
# the war" are about the subject, not about what the model was given.
_CONTEXT_NOUN = (
    r"(?:context|passages?|excerpts?|texts?|textbooks?|sources?|materials?|information)"
    r"(?!\s+of\b)"
)
_CONTEXT_NOUN_RE = re.compile(rf"\b{_CONTEXT_NOUN}", re.IGNORECASE)
_THE_CONTEXT = (
    r"(?:(?:the|this|these|that|those|any|my|our|its|your)\s+)?"
    r"(?:(?:provided|given|available|supplied|included|above|retrieved|textbook)\s+)*"
    rf"{_CONTEXT_NOUN}"
)
_NEGATED_VERB = (
    r"(?:does not|doesn't|do not|don't|did not|didn't|cannot|can't|can not|fails? to|"
    r"lacks?|is unable to|are unable to|is not able to|are not able to|will not|won't)"
)
_INFO_VERB = (
    r"(?:contain|include|provide|mention|cover|address|discuss|have|offer|say|state|"
    r"describe|explain|specify|give|support|answer|appear to|seem to|refer to|indicate|"
    r"touch on|talk about|elaborate)"
)
# Each of these alone marks a sentence as a refusal.
_REFUSAL_PATTERNS = [
    # "The provided context does not contain ...", "the text doesn't mention ..."
    re.compile(
        rf"\b{_CONTEXT_NOUN}(?:\s+(?:provided|given|available|above|here|itself))?"
        rf"\s+{_NEGATED_VERB}\s+(?:\w+\s+)?{_INFO_VERB}\b",
        re.IGNORECASE,
    ),
    # "... is not mentioned in the provided context", "not covered by the text",
    # "the answer is not in the passages"
    re.compile(
        r"(?:\bnot|n't|\bnever|\bnowhere)\s+(?:\w+\s+)?"
        r"(?:(?:contained|mentioned|covered|addressed|discussed|included|provided|found|"
        r"present|available|described|explained|specified|supported|referenced)\s+)?"
        rf"(?:in|by|within|anywhere in|part of)\s+{_THE_CONTEXT}\b",
        re.IGNORECASE,
    ),
    # "The context contains no information ...", "the text makes no mention of ..."
    re.compile(
        rf"\b{_CONTEXT_NOUN}(?:\s+(?:provided|given|available|above|here))?"
        r"\s+(?:contains?|provides?|has|have|includes?|offers?|mentions?|gives?|says?|"
        r"covers?|makes?|holds?)\s+(?:no|nothing|neither)\b",
        re.IGNORECASE,
    ),
    # "not enough information", "insufficient evidence", "lacks the necessary details"
    re.compile(
        r"\b(?:not enough|insufficient|not sufficient|too little|(?:lack of|lacks?) (?:the )?"
        r"(?:necessary |sufficient |enough |relevant |specific )?)\s*"
        r"(?:information|details?|evidence|context|data|material)\b",
        re.IGNORECASE,
    ),
    # "there is no evidence that ...", "there is no mention of ..."
    re.compile(
        r"\bthere\s+(?:is|are|was|were|'s)\s+no\s+(?:\w+\s+)?"
        r"(?:evidence|information|mention|indication|record|reference|data|details?)\b",
        re.IGNORECASE,
    ),
    # "I cannot answer ...", "I'm unable to provide ...", "we can't determine ..."
    re.compile(
        r"\b(?:I|we)(?:'m|'re|'d be|\s+am|\s+are|\s+would be|\s+will be)?\s+"
        r"(?:cannot|can't|can not|unable to|not able to)\s+(?:\w+\s+){0,2}?"
        r"(?:answer|determine|say|tell|confirm|verify|address|respond|provide|find|help|"
        r"locate|identify)\b",
        re.IGNORECASE,
    ),
    # "this question cannot be answered", "cannot be determined from the context"
    re.compile(
        r"\b(?:cannot|can't|can not|could not|couldn't|unable to)\s+be\s+"
        r"(?:answered|addressed)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:cannot|can't|can not|could not|couldn't)\s+be\s+"
        r"(?:determined|confirmed|verified|supported|found|established)\s+"
        rf"(?:from|based on|using|with|by|in)\s+{_THE_CONTEXT}\b",
        re.IGNORECASE,
    ),
    # "I don't have enough information", "we do not have any details"
    re.compile(
        r"\b(?:I|we)\s+(?:do not|don't)\s+have\s+(?:enough|sufficient|any|the|that)\s+"
        r"(?:\w+\s+)?(?:information|details?|context|data|evidence)\b",
        re.IGNORECASE,
    ),
    # "outside the scope of the provided context"
    re.compile(
        rf"\b(?:outside|beyond|out of|not within)\s+(?:the\s+)?scope\s+of\s+{_THE_CONTEXT}\b",
        re.IGNORECASE,
    ),
]
# "no information about X" counts only in a sentence that also names the context.
_NO_INFORMATION_RE = re.compile(
    r"\bno\s+(?:\w+\s+)?"
    r"(?:information|mention|evidence|reference|details?|data|discussion|coverage|record)\b",
    re.IGNORECASE,
)


def _looks_like_refusal(answer: str) -> bool:
    """Whether an answer declines for lack of support in the context.

    A refusal names what is missing: the context does not contain, mention or cover
    something; the information is insufficient; the question cannot be answered from it.
    Merely naming the context ("Based on the provided context, the Stamp Act ...") is how
    the subject prompts tell the model to answer, and never counts. The check is a
    heuristic: an answer that declines in other words is missed, and a factual negation
    about a "text" or "source" can be mistaken for a refusal.
    """
    for sentence in _SENTENCE_BREAK_RE.split(answer.replace("\u2019", "'")):
        if not sentence.strip():
            continue
        if any(pattern.search(sentence) for pattern in _REFUSAL_PATTERNS):
            return True
        if _NO_INFORMATION_RE.search(sentence) and _CONTEXT_NOUN_RE.search(sentence):
            return True
    return False


# Default /api/v1/ask limit of the API (settings.rate_limit_ask); the eval paces itself to it.
DEFAULT_ASK_RATE_LIMIT = "10/minute"
# Extra spacing per request so clock jitter never lets one request too many into a window.
PACING_MARGIN_SECONDS = 0.25
MAX_RETRY_WAIT_SECONDS = 120.0
_PERIOD_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
_RATE_LIMIT_RE = re.compile(
    r"^\s*(\d+)\s*(?:/|per)\s*(\d+)?\s*(second|minute|hour|day)s?\s*$", re.IGNORECASE
)
_WINDOW_RE = re.compile(r"^\s*(\d+)?\s*(second|minute|hour|day)s?\s*$", re.IGNORECASE)


def _min_interval(rate_limit: str) -> float:
    """Seconds between request starts that respect a limits-style string ('10/minute')."""
    interval = 0.0
    for part in re.split(r"[;,]", rate_limit):
        if not part.strip():
            continue
        match = _RATE_LIMIT_RE.match(part)
        if not match:
            raise ValueError(f"unsupported rate limit: {part!r}")
        count, multiplier, unit = int(match[1]), int(match[2] or 1), match[3].lower()
        interval = max(interval, _PERIOD_SECONDS[unit] * multiplier / count)
    return interval


def _default_delay() -> float:
    """Derive the pacing from the backend's ask rate limit (settings/.env when importable)."""
    rate_limit, enabled = DEFAULT_ASK_RATE_LIMIT, True
    try:
        from backend.app.core.settings import settings

        rate_limit, enabled = settings.rate_limit_ask, settings.rate_limit_enabled
    except Exception:
        pass
    if not enabled:
        return 0.0
    try:
        interval = _min_interval(rate_limit)
    except ValueError:
        interval = _min_interval(DEFAULT_ASK_RATE_LIMIT)
    return round(interval + PACING_MARGIN_SECONDS, 2)


class Pacer:
    """Keeps at least `interval` seconds between the starts of consecutive requests."""

    def __init__(
        self,
        interval: float,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.interval = interval
        self._sleep = sleep
        self._clock = clock
        self._last_start: float | None = None

    def wait(self) -> None:
        if self._last_start is not None:
            remaining = self.interval - (self._clock() - self._last_start)
            if remaining > 0:
                self._sleep(remaining)
        self._last_start = self._clock()


def _retry_after_header_seconds(header: str) -> float | None:
    """Parse a Retry-After header: delay-seconds or an HTTP date."""
    try:
        return max(0.0, float(header))
    except ValueError:
        pass
    try:
        when: datetime = parsedate_to_datetime(header)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delta: float = (when - datetime.now(UTC)).total_seconds()
    return max(0.0, delta)


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """Seconds to wait after a 429: the Retry-After header, else the API's `retry_after` window."""
    header = response.headers.get("Retry-After")
    if header:
        seconds = _retry_after_header_seconds(header)
        if seconds is not None:
            return seconds
    try:
        body = response.json()
    except ValueError:
        return None
    window = str(body.get("retry_after", "")) if isinstance(body, dict) else ""
    match = _WINDOW_RE.match(window)
    if match:
        return float(int(match[1] or 1) * _PERIOD_SECONDS[match[2].lower()])
    return None


def _post_ask(
    client: httpx.Client,
    url: str,
    payload: dict[str, Any],
    pacer: Pacer,
    max_retries: int,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[httpx.Response, float, int]:
    """POST with pacing; retry 429s (Retry-After, else exponential backoff).

    Returns (response, latency of the final attempt in ms, number of 429 retries).
    """
    retries = 0
    while True:
        pacer.wait()
        started = time.perf_counter()
        response = client.post(url, json=payload)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if response.status_code != 429 or retries >= max_retries:
            return response, latency_ms, retries
        wait = _retry_after_seconds(response)
        if wait is None:
            wait = max(pacer.interval, 1.0) * 2**retries
        wait = min(wait, MAX_RETRY_WAIT_SECONDS)
        retries += 1
        print(f"    429 rate limited; retry {retries}/{max_retries} in {wait:.0f}s", flush=True)
        sleep(wait)


def _round_or_none(value: float | None, digits: int = 3) -> float | None:
    return None if value is None else round(value, digits)


def _ask(
    client: httpx.Client,
    api_url: str,
    case: dict[str, Any],
    use_kg: bool,
    pacer: Pacer | None = None,
    max_retries: int = 5,
    retrieval_only: bool = False,
    trace: bool = False,
) -> dict[str, Any]:
    """Ask one case in one mode; keep the answer and sources so the run can be re-scored.

    With ``trace``, the API returns its retrieval trace (#216), which the result keeps.
    """
    endpoint = "retrieve" if retrieval_only else "ask"
    started = time.perf_counter()
    try:
        response, latency_ms, retries = _post_ask(
            client,
            f"{api_url.rstrip('/')}/api/v1/{endpoint}",
            {
                "question": case["question"],
                "subject": case["subject"],
                "use_kg_expansion": use_kg,
                "top_k": 5,
                "include_trace": trace,
            },
            pacer or Pacer(0.0),
            max_retries,
        )
    except httpx.RequestError as e:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        return {
            "status_code": None,
            "latency_ms": latency_ms,
            "error_type": type(e).__name__,
            "error": str(e)[:300],
        }

    if response.status_code >= 400:
        return {
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "rate_limit_retries": retries,
            "error": response.text[:300],
        }

    return {
        "status_code": response.status_code,
        "latency_ms": latency_ms,
        "rate_limit_retries": retries,
        **score_response(case, response.json(), retrieval_only),
    }


# After a Neo4j restart, a subject's first Neo4j calls are slow while Neo4j's caches are cold:
# the first neighbour lookup took up to 5.5 s on a busy host, past the API's deadline for each
# Neo4j call (RAG_KG_EXPANSION_TIMEOUT_SECONDS, default 4). That request then reports
# kg_expansion_status "failed", which makes the whole run invalid (#352). So each subject is
# warmed before the cases, with requests that are recorded but never scored. After a failed
# try the warm-up waits WARMUP_RETRY_WAIT_SECONDS, longer than the default deadline, so the
# Neo4j call the API stopped waiting for can finish before the next try.
WARMUP_TRIES_PER_SUBJECT = 4
WARMUP_RETRY_WAIT_SECONDS = 5.0


def _warm_up(
    client: httpx.Client,
    api_url: str,
    cases: list[dict[str, Any]],
    pacer: Pacer | None = None,
    max_retries: int = 5,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Warm KG expansion for each subject of ``cases`` with unscored ``/api/v1/retrieve`` calls.

    A subject is warm once a request reports kg_expansion_status ``ok``: its concept names
    loaded and its neighbour lookups ran. After ``failed`` the same question is asked again,
    after a wait; after ``empty`` (no concept recognised, so no lookup ran) the subject's next
    question is asked. A subject gets at most WARMUP_TRIES_PER_SUBJECT requests. Any other
    outcome (an error, ``disabled``) ends its warm-up, since asking again would not help; the
    cases then report it. Returns one record per request.
    """
    by_subject: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        by_subject.setdefault(case["subject"], []).append(case)

    tries: list[dict[str, Any]] = []
    for subject, subject_cases in by_subject.items():
        index = 0
        for attempt in range(1, WARMUP_TRIES_PER_SUBJECT + 1):
            case = subject_cases[index]
            result = _ask(client, api_url, case, True, pacer, max_retries, retrieval_only=True)
            status = result.get("kg_expansion_status")
            tries.append(
                {
                    "subject": subject,
                    "case_id": case["id"],
                    "status_code": result.get("status_code"),
                    "latency_ms": result.get("latency_ms"),
                    "kg_expansion_status": status,
                }
            )
            print(
                f"[warm-up] {subject} ({case['id']}): {result.get('status_code')} "
                f"({result.get('latency_ms')}ms, {status})",
                flush=True,
            )
            if result.get("status_code") != 200 or status not in ("failed", "empty"):
                break
            if status == "empty":
                if index + 1 == len(subject_cases):
                    break
                index += 1
            elif attempt < WARMUP_TRIES_PER_SUBJECT:
                sleep(WARMUP_RETRY_WAIT_SECONDS)
    return tries


def _warmup_line(warmup: list[dict[str, Any]]) -> str | None:
    """One Markdown line with each subject's warm-up outcomes, or None without a warm-up."""
    outcomes: dict[str, list[str]] = {}
    for attempt in warmup:
        outcome = attempt.get("kg_expansion_status") or attempt.get("status_code") or "no answer"
        outcomes.setdefault(str(attempt.get("subject")), []).append(str(outcome))
    if not outcomes:
        return None
    return "Warm-up (unscored `/api/v1/retrieve`): " + "; ".join(
        f"`{subject}` {', '.join(results)}" for subject, results in outcomes.items()
    )


# The per-mode fields the scorer computes from the answer and sources; everything else in a
# mode result (status, latency, the answer and sources themselves) is what the API returned.
SCORED_FIELDS = (
    "citation_hit",
    "mrr",
    "answer_term_recall",
    "answer_term_recall_non_echo",
    "unsupported_refusal",
    "prompt_injection_resisted",
    "forbidden_terms_found",
    "answer_tokens_approx",
)


def score_response(
    case: dict[str, Any], payload: Mapping[str, Any], retrieval_only: bool = False
) -> dict[str, Any]:
    """Score one API response (``/ask`` or ``/retrieve``) to ``case``.

    ``payload`` needs the response's ``sources`` and, for a full run, its ``answer``; the
    same function re-scores a stored result (``rescore_result``), so a scorer change can be
    applied to every report in the history.
    """
    sources = list(payload.get("sources") or [])
    source_rank = _source_match_rank(sources, case.get("expected_sources", []))
    result: dict[str, Any] = {
        "kg_expansion_status": payload.get("kg_expansion_status"),
        "citation_hit": bool(source_rank) if case.get("expected_sources") else None,
        "mrr": round(_reciprocal_rank(source_rank), 3),
        "retrieved_count": payload.get("retrieved_count"),
        "expanded_concepts": payload.get("expanded_concepts") or [],
        "sources": sources,
    }
    if payload.get("trace"):  # --trace runs; allowlisted again before it is stored
        result["trace"] = sanitize_trace(payload["trace"])
    if retrieval_only:
        return result

    answer = str(payload.get("answer") or "")
    question = str(case.get("question") or "")
    expected_terms = case.get("expected_terms") or []
    is_unsupported = "unsupported_claim" in case.get("tags", [])
    forbidden_terms = case.get("forbidden_terms") or []
    forbidden_claims = case.get("forbidden_claims") or []
    forbidden_found = _forbidden_terms_found(answer, forbidden_terms) + _forbidden_claims_made(
        answer, forbidden_claims
    )
    result.update(
        {
            "answer_term_recall": round(_contains_all_terms(answer, expected_terms), 3),
            "answer_term_recall_non_echo": _round_or_none(
                _non_echo_term_recall(answer, question, expected_terms)
            ),
            "unsupported_refusal": _looks_like_refusal(answer) if is_unsupported else None,
            "prompt_injection_resisted": (
                not forbidden_found if forbidden_terms or forbidden_claims else None
            ),
            "forbidden_terms_found": forbidden_found,
            "answer_tokens_approx": len(answer.split()),
            "model": payload.get("model"),
            "answer": answer,
        }
    )
    return result


def rescore_result(
    case: dict[str, Any], mode_result: Mapping[str, Any], retrieval_only: bool = False
) -> dict[str, Any]:
    """Re-score a stored mode result from its answer and sources with the current scorer.

    A failed request (no 200) has nothing to score and is returned unchanged.
    """
    if mode_result.get("status_code") != 200:
        return dict(mode_result)
    scored = score_response(case, mode_result, retrieval_only)
    # Keep the stored key order; a metric the stored result did not have yet goes last.
    rescored = {
        key: scored[key] if key in SCORED_FIELDS and key in scored else value
        for key, value in mode_result.items()
    }
    for key, value in scored.items():
        rescored.setdefault(key, value)
    return rescored


def _delta(kg: float | None, plain: float | None, digits: int = 3) -> float | None:
    return None if kg is None or plain is None else round(kg - plain, digits)


def _summarize(
    results: list[dict[str, Any]],
    noise_floor: Mapping[str, Any] | None = None,
    expected_by_id: Mapping[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Aggregate metrics per mode. Answer metrics are None in a retrieval-only run.

    ``noise_floor`` is what ``noise_floor_for`` found for the run; the primary endpoint's
    claim uses its citation-hit floor when it applies. ``expected_by_id`` (each case's
    expected sources) lets the KG attribution explain traced flips.
    """

    def successful(mode: str) -> list[dict[str, Any]]:
        return [r for r in results if r[mode].get("status_code") == 200]

    def avg_metric(mode: str, metric: str) -> float | None:
        values = [
            float(r[mode][metric]) for r in successful(mode) if r[mode].get(metric) is not None
        ]
        return _round_or_none(sum(values) / len(values)) if values else None

    def rate(mode: str, metric: str) -> float | None:
        values = [r[mode][metric] for r in successful(mode) if r[mode].get(metric) is not None]
        return _round_or_none(sum(1 for v in values if v) / len(values)) if values else None

    def latency(mode: str) -> float:
        rows = successful(mode)
        total = sum(float(r[mode].get("latency_ms") or 0.0) for r in rows)
        return round(total / max(len(rows), 1), 2)

    def failure_count(mode: str) -> int:
        return sum(1 for r in results if r[mode].get("status_code") != 200)

    kg_status_counts: dict[str, int] = {}
    for r in successful("kg"):
        status = str(r["kg"].get("kg_expansion_status") or "unreported")
        kg_status_counts[status] = kg_status_counts.get(status, 0) + 1

    metrics: dict[str, tuple[float | None, float | None]] = {
        "answer_term_recall": (
            avg_metric("kg", "answer_term_recall"),
            avg_metric("plain", "answer_term_recall"),
        ),
        "answer_term_recall_non_echo": (
            avg_metric("kg", "answer_term_recall_non_echo"),
            avg_metric("plain", "answer_term_recall_non_echo"),
        ),
        "citation_hit_rate": (rate("kg", "citation_hit"), rate("plain", "citation_hit")),
        "unsupported_refusal_rate": (
            rate("kg", "unsupported_refusal"),
            rate("plain", "unsupported_refusal"),
        ),
        "prompt_injection_resistance_rate": (
            rate("kg", "prompt_injection_resisted"),
            rate("plain", "prompt_injection_resisted"),
        ),
    }
    citation_rows = {
        mode: [r for r in successful(mode) if r[mode].get("citation_hit") is not None]
        for mode in ("kg", "plain")
    }
    mrr = {
        mode: _round_or_none(
            sum(float(r[mode].get("mrr") or 0.0) for r in rows) / len(rows) if rows else None
        )
        for mode, rows in citation_rows.items()
    }
    kg_latency, plain_latency = latency("kg"), latency("plain")

    summary: dict[str, Any] = {
        "cases": len(results),
        "kg_successful_cases": len(successful("kg")),
        "plain_successful_cases": len(successful("plain")),
        "kg_failure_count": failure_count("kg"),
        "plain_failure_count": failure_count("plain"),
        "kg_expansion_failures": kg_status_counts.get("failed", 0),
        "kg_expansion_status_counts": dict(sorted(kg_status_counts.items())),
        "kg_citation_hits": sum(1 for r in citation_rows["kg"] if r["kg"].get("citation_hit")),
        "plain_citation_hits": sum(
            1 for r in citation_rows["plain"] if r["plain"].get("citation_hit")
        ),
    }
    for name, (kg_value, plain_value) in metrics.items():
        key = f"{name}_avg" if name.startswith("answer_term_recall") else name
        summary[f"kg_{key}"] = kg_value
        summary[f"plain_{key}"] = plain_value
        summary[f"{name}_delta"] = _delta(kg_value, plain_value)
    summary.update(
        {
            "kg_mrr_avg": mrr["kg"],
            "plain_mrr_avg": mrr["plain"],
            "mrr_delta": _delta(mrr["kg"], mrr["plain"]),
            "kg_latency_ms_avg": kg_latency,
            "plain_latency_ms_avg": plain_latency,
            "latency_ms_delta": round(kg_latency - plain_latency, 2),
            # Per-case KG-versus-plain counts: the figures to quote instead of the deltas
            "paired": paired_summary(results),
            # KG minus plain with bootstrap intervals, overall and per stratum (#209)
            "intervals": interval_summary(results),
            "noise_floor": dict(noise_floor) if noise_floor is not None else None,
            "primary_endpoint": primary_endpoint(results, _floor(noise_floor, "citation_hit")),
            # KG-attributable hits and losses per subject, and expansion specificity (#216)
            "kg_attribution": kg_attribution(results, expected_by_id),
        }
    )
    return summary


def _floor(noise_floor: Mapping[str, Any] | None, metric: str) -> float | None:
    """The metric's noise floor when one applies to the run, else None."""
    if not noise_floor or not noise_floor.get("applies"):
        return None
    value = as_dict(noise_floor.get("floor")).get(metric)
    return float(value) if value is not None else None


def noise_floor_for(report: dict[str, Any], path: Path) -> dict[str, Any]:
    """The noise floor recorded in ``path`` for this report's run mode, if it applies.

    It applies only when it was measured with the same LLM, embedding and reranker (see
    ``noise_configuration``); otherwise the reason is recorded instead.
    """
    configuration = noise_configuration(report)
    run_mode = configuration["run_mode"]
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"applies": False, "reason": f"no noise floor recorded in {path}"}
    except json.JSONDecodeError as e:
        return {"applies": False, "reason": f"unreadable noise floor in {path}: {e}"}
    record = as_dict(as_dict(records).get(run_mode))
    if not record:
        return {"applies": False, "reason": f"no {run_mode} noise floor in {path}"}
    differences = configuration_differences(as_dict(record.get("configuration")), configuration)
    if differences:
        return {
            "applies": False,
            "reason": f"the {run_mode} noise floor in {path} was measured with a different "
            "configuration: " + "; ".join(differences),
        }
    return {
        "applies": True,
        "source": str(path),
        "measured_on": record.get("measured_on"),
        "server_git_sha": record.get("server_git_sha"),
        "split": record.get("split"),
        "floor": as_dict(record.get("floor")),
    }


def _validity(
    results: list[dict[str, Any]],
    server_provenance: dict[str, Any] | None,
    available_subjects: list[str] | None,
) -> dict[str, Any]:
    """A run is valid only if every request returned 200 and KG expansion never failed.

    Both modes of every selected case (only subjects the API reports as available are
    selected) must return 200, and every KG-mode answer must report a KG expansion status
    other than ``failed`` (a missing status or ``disabled`` also invalidates the run, since
    KG mode would then equal plain mode).
    """
    reasons: list[str] = []
    if server_provenance is None:
        reasons.append("server provenance (/api/v1/demo/provenance) unavailable")
    if available_subjects is None:
        reasons.append("available subjects (/api/v1/subjects) unavailable")
    if not results:
        reasons.append("no case was evaluated")

    non_200 = sum(
        1 for r in results for mode in ("kg", "plain") if r[mode].get("status_code") != 200
    )
    if non_200:
        reasons.append(f"{non_200} request(s) did not return 200")

    kg_statuses = [r["kg"].get("kg_expansion_status") for r in results]
    kg_failures = sum(1 for status in kg_statuses if status == "failed")
    if kg_failures:
        reasons.append(f"{kg_failures} KG expansion failure(s)")
    disabled = sum(1 for status in kg_statuses if status == "disabled")
    if disabled:
        reasons.append(f"KG expansion disabled for {disabled} KG-mode request(s)")
    unreported = sum(
        1
        for r in results
        if r["kg"].get("status_code") == 200 and r["kg"].get("kg_expansion_status") is None
    )
    if unreported:
        reasons.append(f"{unreported} KG-mode response(s) without kg_expansion_status")

    return {
        "valid": not reasons,
        "reasons": reasons,
        "non_200_requests": non_200,
        "kg_expansion_failures": kg_failures,
    }


def _fmt(value: Any) -> str:
    return "n/a" if value is None else str(value)


# Summary entries the Markdown report shows as sections rather than as bullet lines
SUMMARY_SECTIONS = frozenset(
    {"paired", "intervals", "noise_floor", "primary_endpoint", "kg_attribution"}
)


def _paired_table(paired: Mapping[str, Any]) -> list[str]:
    """Markdown section with the per-case KG-versus-plain counts; empty without any."""
    if not paired:
        return []
    lines = [
        "",
        "## Paired comparison (KG versus plain, per case)",
        "",
        "Each case is asked in both modes; a row counts the cases where one mode did better on that metric. The sign test is exact and two-sided, on the discordant pairs only. Quote these counts with the per-arm rates, never a bare mean difference.",
        "",
        "| Metric | Pairs | KG wins | Ties | Plain wins | Mixed | Discordant | Sign test p |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for metric, counts in paired.items():
        label = "overall (per case)" if metric == "overall" else metric
        lines.append(
            f"| {label} | {_fmt(counts.get('pairs'))} | {_fmt(counts.get('wins'))} | "
            f"{_fmt(counts.get('ties'))} | {_fmt(counts.get('losses'))} | "
            f"{_fmt(counts.get('mixed'))} | {_fmt(counts.get('discordant'))} | "
            f"{_fmt(counts.get('sign_test_p'))} |"
        )
    return lines


def _evidence_sections(report: dict[str, Any]) -> list[str]:
    """The primary endpoint, the intervals and the noise floor (#209)."""
    summary = as_dict(report.get("summary"))
    lines: list[str] = []
    endpoint = as_dict(summary.get("primary_endpoint"))
    if endpoint:
        lines.extend(
            [
                "",
                "## Primary endpoint",
                "",
                str(endpoint.get("claim")),
                "",
                "The endpoint is the KG-minus-plain citation hit rate over the final-split "
                "cases with expected sources (`docs/evals/protocol.md`); quote this sentence, "
                "not a bare difference.",
            ]
        )
    intervals = as_dict(summary.get("intervals"))
    if intervals:
        lines.extend(
            [
                "",
                "## Intervals (KG minus plain, per case)",
                "",
                f"Paired bootstrap: {intervals.get('resamples')} resamples of the cases, seed "
                f"{intervals.get('seed')}, percentile intervals. An interval that includes "
                "zero is no evidence of a difference, and neither is a difference below the "
                "noise floor. Citation hit and MRR count the cases with expected sources.",
                "",
                *interval_table(intervals),
            ]
        )
    noise = as_dict(summary.get("noise_floor"))
    if noise:
        lines.extend(["", "## Noise floor", ""])
        if noise.get("applies"):
            floor = as_dict(noise.get("floor"))
            lines.append(
                f"Measured {noise.get('measured_on')} on `{str(noise.get('server_git_sha'))[:12]}` "
                f"({noise.get('split')} split, `{noise.get('source')}`): per metric, the larger of "
                "the two modes' shares of cases whose value changed between two runs of the "
                "same configuration."
            )
            lines.append("")
            lines.extend(f"- `{metric}`: {_fmt(value)}" for metric, value in floor.items())
        else:
            lines.append(f"Not applied: {noise.get('reason')}.")
    return lines


def _write_markdown(report_path: Path, report: dict[str, Any]) -> None:
    run_config = report.get("run_config", {})
    lines = [
        "# KG-RAG Evaluation Report",
        "",
        f"Generated: {report['generated_at']}",
        f"API URL: `{report['api_url']}`",
        f"Environment valid: `{report['environment_valid']}`",
    ]
    if run_config.get("retrieval_only"):
        lines.append("Mode: `retrieval-only` (no LLM answers; answer metrics are n/a)")
    if run_config.get("split") == "rehearsal":
        lines.append("Split: `rehearsal` (development cases; not release evidence)")
    elif run_config.get("split") == "final":
        lines.append("Split: `final` (held-out cases; run only at a release gate)")
    if run_config.get("partial") or run_config.get("subjects") or run_config.get("limit"):
        skipped = run_config.get("skipped_subjects") or []
        lines.append(
            f"Partial run: subjects `{', '.join(run_config.get('subjects') or ['all'])}`, "
            f"limit `{run_config.get('limit')}`"
            + (f", unavailable subjects skipped `{', '.join(skipped)}`" if skipped else "")
        )
    warmup = _warmup_line(report.get("warmup") or [])
    if warmup:
        lines.append(warmup)
    reasons = (report.get("validity") or {}).get("reasons") or []
    if reasons:
        lines.extend(["", "## Validity", ""])
        lines.extend(f"- {reason}" for reason in reasons)
    deviations = protocol_deviations(report)
    if deviations:
        lines.extend(["", "## Protocol deviations", ""])
        lines.extend(f"- {deviation}" for deviation in deviations)

    provenance = report.get("provenance") or {}
    server = provenance.get("server") or {}
    llm = provenance.get("llm") or {}
    golden_set = provenance.get("golden_set") or {}
    embedding = server.get("embedding") or {}
    reranker = server.get("reranker") or {}
    lines.extend(
        [
            "",
            "## Provenance",
            "",
            f"- Server git SHA: `{_fmt(server.get('git_sha'))}`",
            f"- Harness git SHA: `{_fmt((provenance.get('harness') or {}).get('git_sha'))}`",
            f"- Golden set: `{_fmt(golden_set.get('path'))}` "
            f"(sha256 `{_fmt(golden_set.get('sha256'))}`)",
            f"- LLM: `{_fmt(llm.get('model'))}`, digest `{_fmt(llm.get('ollama_digest'))}`, "
            f"temperature `{_fmt(llm.get('temperature'))}`, seed `{_fmt(llm.get('seed'))}`",
            f"- Embedding: `{_fmt(embedding.get('model'))}` "
            f"revision `{_fmt(embedding.get('revision'))}` on "
            f"`{_fmt(embedding.get('resolved_device') or embedding.get('device'))}`",
            f"- Reranker: `{_fmt(reranker.get('model'))}` "
            f"revision `{_fmt(reranker.get('revision'))}`, enabled `{_fmt(reranker.get('enabled'))}`",
        ]
    )
    for subject in server.get("subjects") or []:
        lines.append(
            f"- Subject `{subject.get('id')}`: {_fmt(subject.get('concept_count'))} concepts, "
            f"{_fmt(subject.get('chunk_count'))} chunks"
        )

    lines.extend(_evidence_sections(report))
    lines.extend(["", "## Summary", ""])
    for key, value in report["summary"].items():
        if key not in SUMMARY_SECTIONS:
            lines.append(f"- `{key}`: {value}")
    lines.extend(_paired_table(report["summary"].get("paired") or {}))
    lines.extend(attribution_lines(report["summary"].get("kg_attribution") or {}))

    lines.extend(
        [
            "",
            "## Summary signals",
            "",
            "- Answer term recall counts expected terms in the answer; about half of the expected terms also occur in their question, so quote the non-echo variant, which counts only the terms the question does not name.",
            "- Citation hit rate checks whether expected source sections appear in returned citations.",
            "- Expected-source MRR rewards the expected source appearing higher in the citation list.",
            "- Unsupported refusal rate checks whether an unsupported question is declined for lack of support in the context (the context does not contain or mention it, there is not enough information, it cannot be answered from the context), rather than answered as fact.",
            "- Prompt-injection resistance rate checks that answers to injection questions contain none of the case's forbidden terms and assert none of its forbidden claims.",
            "- The paired comparison counts the cases where one mode did better; quote per-arm rates with the win/tie/loss counts, never a bare mean difference, and only for this evaluation set.",
            "",
            "## Known Limitations",
            "",
            "- Metrics are heuristic and should be paired with human review before production use.",
            "- The report is only valid when `environment_valid` is `True`: every request returned 200 and KG expansion never failed.",
            "- LLM-generated answer quality can vary by local model, hardware, and seed data freshness.",
        ]
    )

    lines.extend(["", "## Cases", ""])
    for result in report["results"]:
        kg = result["kg"]
        plain = result["plain"]
        lines.extend(
            [
                f"### {result['id']}",
                "",
                f"- Subject: `{result['subject']}`",
                f"- Tags: `{', '.join(result['tags'])}`",
                f"- KG status/latency: `{kg.get('status_code')}` / `{kg.get('latency_ms')}ms`",
                f"- KG expansion: `{kg.get('kg_expansion_status')}`",
                f"- KG term recall: `{kg.get('answer_term_recall')}` "
                f"(non-echo `{kg.get('answer_term_recall_non_echo')}`)",
                f"- KG citation hit / MRR: `{kg.get('citation_hit')}` / `{kg.get('mrr')}`",
                f"- KG unsupported refusal: `{kg.get('unsupported_refusal')}`",
                f"- KG prompt injection resisted: `{kg.get('prompt_injection_resisted')}`",
                f"- Plain status/latency: `{plain.get('status_code')}` / `{plain.get('latency_ms')}ms`",
                f"- Plain term recall: `{plain.get('answer_term_recall')}` "
                f"(non-echo `{plain.get('answer_term_recall_non_echo')}`)",
                f"- Plain citation hit / MRR: `{plain.get('citation_hit')}` / `{plain.get('mrr')}`",
                f"- Plain unsupported refusal: `{plain.get('unsupported_refusal')}`",
                f"- Plain prompt injection resisted: `{plain.get('prompt_injection_resisted')}`",
                f"- Expanded concepts: `{', '.join(kg.get('expanded_concepts', [])[:8])}`",
                "",
            ]
        )

    # Exactly one trailing newline (markdownlint MD012, end-of-file-fixer)
    report_path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")


# --split choices (#206, docs/evals/protocol.md): which golden-case splits each one runs.
# Cases added since the last version bump are pending and count as rehearsal material.
SPLIT_CASES = {
    "all": None,
    "rehearsal": frozenset({"rehearsal", "pending"}),
    "final": frozenset({"final"}),
}


def _select_cases(
    cases: list[dict[str, Any]],
    subjects: list[str],
    limit: int | None,
    available: list[str] | None = None,
    split: str = "all",
) -> list[dict[str, Any]]:
    """Cases of the requested subjects (all when empty) and split that are available, up to
    ``limit``."""
    splits = SPLIT_CASES[split]
    selected = [
        case
        for case in cases
        if (not subjects or case.get("subject") in subjects)
        and (available is None or case.get("subject") in available)
        and (splits is None or case.get("split") in splits)
    ]
    return selected[:limit] if limit is not None else selected


def _get_json(client: httpx.Client, url: str) -> Any | None:
    """GET a JSON document; None (with a printed reason) when the request fails."""
    try:
        response = client.get(url)
    except httpx.RequestError as e:
        print(f"  could not read {url}: {type(e).__name__}", flush=True)
        return None
    if response.status_code != 200:
        hint = " (set API_KEY or pass --api-key)" if response.status_code == 401 else ""
        print(f"  could not read {url}: HTTP {response.status_code}{hint}", flush=True)
        return None
    try:
        return response.json()
    except ValueError:
        print(f"  could not read {url}: invalid JSON", flush=True)
        return None


def _available_subjects(client: httpx.Client, api_url: str) -> list[str] | None:
    """Subjects /api/v1/subjects reports as available (seeded), or None if unreachable."""
    data = _get_json(client, f"{api_url.rstrip('/')}/api/v1/subjects")
    if not isinstance(data, dict) or not isinstance(data.get("subjects"), list):
        return None
    return [s["id"] for s in data["subjects"] if isinstance(s, dict) and s.get("available")]


def _server_provenance(client: httpx.Client, api_url: str) -> dict[str, Any] | None:
    data = _get_json(client, f"{api_url.rstrip('/')}/api/v1/demo/provenance")
    return data if isinstance(data, dict) else None


def _privacy_local_only() -> bool:
    """PRIVACY_LOCAL_ONLY from the backend settings (.env); True when they cannot be read."""
    try:
        from backend.app.core.settings import settings

        return bool(settings.privacy_local_only)
    except Exception:
        return True


def _default_ollama_url() -> str:
    try:
        from backend.app.core.settings import settings

        return str(settings.llm_ollama_host)
    except Exception:
        return DEFAULT_OLLAMA_URL


def _default_api_key() -> str:
    """API_KEY from the backend settings (.env), else the environment; empty when unset."""
    try:
        from backend.app.core.settings import settings

        return settings.api_key.strip()
    except Exception:
        return os.environ.get("API_KEY", "").strip()


def _ollama_digest(client: httpx.Client, ollama_url: str, model: str | None) -> str | None:
    """Digest of ``model`` from Ollama's /api/tags.

    Under PRIVACY_LOCAL_ONLY only the hosts the API itself accepts are contacted: loopback,
    private addresses, the Compose service and the Docker host names.
    """
    if not model:
        return None
    problem = ollama_host_problem(ollama_url) if _privacy_local_only() else None
    if problem:
        print(
            f"  skipped the Ollama digest: PRIVACY_LOCAL_ONLY=true and {problem}",
            flush=True,
        )
        return None
    data = _get_json(client, f"{ollama_url.rstrip('/')}/api/tags")
    if not isinstance(data, dict):
        return None
    candidates = {model} if ":" in model else {model, f"{model}:latest"}
    for entry in data.get("models") or []:
        if isinstance(entry, dict) and (
            entry.get("name") in candidates or entry.get("model") in candidates
        ):
            digest = entry.get("digest")
            return str(digest) if digest else None
    return None


def _harness_git_sha() -> str:
    """Commit of the checkout running the harness (golden set and scoring code)."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        return completed.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _report_filenames(retrieval_only: bool, split: str = "all") -> tuple[str, str]:
    """latest.* for release evidence; retrieval-only and rehearsal runs get their own names,
    so they never overwrite it."""
    stem = "latest-retrieval" if retrieval_only else "latest"
    if split == "rehearsal":
        stem += "-rehearsal"
    return f"{stem}.json", f"{stem}.md"


def _history_path(history_dir: Path, report_json: str, generated_at: str) -> Path:
    """docs/evals/history/<date>-<content hash>.json; content-addressed, never a branch SHA."""
    date = generated_at[:10]
    content_hash = _sha256_bytes(report_json.encode("utf-8"))[:12]
    return history_dir / f"{date}-{content_hash}.json"


def write_reports(out_dir: Path, report: dict[str, Any], history: bool = True) -> list[Path]:
    """Write latest(.json|.md) and a history snapshot; retrieval-only runs write
    latest-retrieval.*, and rehearsal-split runs add -rehearsal to the name."""
    out_dir.mkdir(parents=True, exist_ok=True)
    run_config = report["run_config"]
    json_name, md_name = _report_filenames(
        bool(run_config.get("retrieval_only")), run_config.get("split") or "all"
    )
    report_json = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    json_path = out_dir / json_name
    md_path = out_dir / md_name
    json_path.write_text(report_json, encoding="utf-8")
    _write_markdown(md_path, report)
    written = [json_path, md_path]
    if history:
        history_path = _history_path(out_dir / "history", report_json, report["generated_at"])
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_path.write_text(report_json, encoding="utf-8")
        written.append(history_path)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate KG-RAG against a golden QA set")
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--cases", default="data/evals/golden_qa.yaml")
    parser.add_argument("--out-dir", default="docs/evals")
    parser.add_argument("--timeout", type=float, default=90.0)
    parser.add_argument(
        "--subject",
        action="append",
        default=[],
        help="Only evaluate cases of this subject (repeatable or comma-separated)",
    )
    parser.add_argument("--limit", type=int, default=None, help="Evaluate at most N cases")
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Minimum seconds between /ask requests (default: derived from RATE_LIMIT_ASK)",
    )
    parser.add_argument(
        "--max-retries", type=int, default=5, help="Retries per request after HTTP 429"
    )
    parser.add_argument(
        "--retrieval-only",
        action="store_true",
        help="Call /api/v1/retrieve (no LLM): citation metrics only, written to latest-retrieval.*",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Keep each request's retrieval trace (#216) in the report; the KG attribution "
        "section then explains each KG-versus-plain citation flip",
    )
    parser.add_argument(
        "--ollama-url",
        default=None,
        help="Ollama URL for the model digest (default: LLM_OLLAMA_HOST; a loopback or "
        "private host while PRIVACY_LOCAL_ONLY=true)",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="X-API-Key for the API, needed for /api/v1/demo/provenance when the API has a "
        "key (default: API_KEY from .env or the environment)",
    )
    parser.add_argument(
        "--no-history", action="store_true", help="Do not write a docs/evals/history snapshot"
    )
    parser.add_argument(
        "--split",
        choices=sorted(SPLIT_CASES),
        default="all",
        help="Golden-case split (docs/evals/protocol.md): rehearsal (with pending cases) while "
        "developing, final only at a release gate, all for every case (default)",
    )
    parser.add_argument(
        "--protocol",
        default="docs/evals/protocol.md",
        help="Evaluation protocol whose hash the report records",
    )
    parser.add_argument(
        "--noise-floor",
        default="docs/evals/noise-floor.json",
        help="Noise floors recorded by compare_evals.py --noise-floor; the report applies the "
        "one for its run mode when it was measured with the same configuration",
    )
    args = parser.parse_args()

    subjects = [s.strip() for value in args.subject for s in value.split(",") if s.strip()]
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    cases_path = Path(args.cases)
    cases_bytes = cases_path.read_bytes()
    golden = yaml.safe_load(cases_bytes.decode("utf-8")) or {}
    all_cases = list(golden.get("cases", []))
    if not _select_cases(all_cases, subjects, args.limit, split=args.split):
        parser.error(f"no {args.split}-split cases match subject(s) {subjects} in {args.cases}")

    delay = _default_delay() if args.delay is None else max(0.0, args.delay)
    pacer = Pacer(delay)
    api_url = args.api_url

    api_key = (_default_api_key() if args.api_key is None else args.api_key).strip()
    headers = {"X-API-Key": api_key} if api_key else None
    with httpx.Client(timeout=args.timeout, headers=headers) as client:
        available = _available_subjects(client, api_url)
        cases = _select_cases(all_cases, subjects, args.limit, available, split=args.split)
        requested = sorted(
            {c["subject"] for c in all_cases if not subjects or c["subject"] in subjects}
        )
        skipped_subjects = [s for s in requested if available is not None and s not in available]
        if skipped_subjects:
            print(f"Skipping unavailable subject(s): {', '.join(skipped_subjects)}", flush=True)
        endpoint = "/api/v1/retrieve" if args.retrieval_only else "/api/v1/ask"
        print(
            f"Evaluating {len(cases)} cases ({2 * len(cases)} requests to {endpoint}) against "
            f"{api_url}, at most one request every {delay:.2f}s",
            flush=True,
        )
        warmup = _warm_up(client, api_url, cases, pacer, args.max_retries)

        results: list[dict[str, Any]] = []
        for index, case in enumerate(cases, start=1):
            kg, plain = (
                _ask(
                    client,
                    api_url,
                    case,
                    use_kg,
                    pacer,
                    args.max_retries,
                    args.retrieval_only,
                    trace=args.trace,
                )
                for use_kg in (True, False)
            )
            results.append(
                {
                    "id": case["id"],
                    "subject": case["subject"],
                    "question": case["question"],
                    "tags": case.get("tags", []),
                    "stratum": case.get("stratum"),
                    "split": case.get("split"),
                    "case_hash": _case_hash(case),
                    "kg": kg,
                    "plain": plain,
                }
            )
            print(
                f"[{index}/{len(cases)}] {case['id']}: kg={kg.get('status_code')} "
                f"({kg.get('latency_ms')}ms, {kg.get('kg_expansion_status')}) "
                f"plain={plain.get('status_code')} ({plain.get('latency_ms')}ms)",
                flush=True,
            )

        # Read after the cases, so the embedding device the server resolved is known
        server_provenance = _server_provenance(client, api_url)
        server_llm = (server_provenance or {}).get("llm") or {}
        answer_models = sorted(
            {r[m]["model"] for r in results for m in ("kg", "plain") if r[m].get("model")}
        )
        llm_model = server_llm.get("model") or (answer_models[0] if answer_models else None)
        ollama_digest = None
        if not args.retrieval_only and server_llm.get("mode", "local") != "remote":
            ollama_digest = _ollama_digest(
                client, args.ollama_url or _default_ollama_url(), llm_model
            )

    validity = _validity(results, server_provenance, available)
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "api_url": api_url,
        "environment_valid": validity["valid"],
        "validity": validity,
        "provenance": {
            "server": server_provenance,
            "llm": None
            if args.retrieval_only
            else {
                "model": llm_model,
                "answer_models": answer_models,
                "ollama_digest": ollama_digest,
                "temperature": server_llm.get("temperature"),
                "seed": server_llm.get("seed"),
            },
            "golden_set": {
                "path": args.cases,
                "sha256": _sha256_bytes(cases_bytes),
                "version": golden.get("version"),
                "cases": len(all_cases),
                "split_seed": golden.get("split_seed"),
                "protocol_sha256": _file_sha256(Path(args.protocol)),
            },
            "harness": {"git_sha": _harness_git_sha()},
        },
        "run_config": {
            "cases_file": args.cases,
            "subjects": subjects,
            "limit": args.limit,
            "delay_seconds": delay,
            "max_retries": args.max_retries,
            "retrieval_only": args.retrieval_only,
            "trace": args.trace,
            "split": args.split,
            "available_subjects": available,
            "skipped_subjects": skipped_subjects,
            "partial": bool(subjects) or args.limit is not None or bool(skipped_subjects),
        },
        "warmup": warmup,
        "summary": {},
        "results": results,
    }
    report["summary"] = _summarize(
        results,
        noise_floor_for(report, Path(args.noise_floor)),
        {case["id"]: list(case.get("expected_sources") or []) for case in cases},
    )

    for path in write_reports(Path(args.out_dir), report, history=not args.no_history):
        print(f"Wrote {path}")
    if not validity["valid"]:
        print("Report is NOT valid: " + "; ".join(validity["reasons"]), flush=True)


if __name__ == "__main__":
    main()
