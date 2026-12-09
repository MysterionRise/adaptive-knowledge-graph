"""
Client-demo readiness endpoints.

These endpoints expose a bounded, read-only summary of demo health without
leaking secrets, file paths, or raw driver errors: failures are reported with fixed
messages, and the underlying error is only logged. /demo/deployment says which kind of
language model answers (with APP_ENV=production only whether it is local or hosted).
/demo/provenance, which names the exact build, models and settings, requires the API key
when one is configured.
"""

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from loguru import logger
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from backend.app.api.validators import error_responses
from backend.app.core.auth import get_request_settings, verify_api_key
from backend.app.core.eval_report import as_dict, is_set, provenance_errors, report_errors
from backend.app.core.settings import Settings, settings
from backend.app.core.subjects import SubjectConfig, get_all_subjects
from backend.app.nlp.llm_client import remote_provider_host
from backend.app.nlp.llm_probe import SET_KEY_AND_MODEL_FIX, check_remote_llm, remote_llm_probe

router = APIRouter(prefix="/demo", tags=["Demo Readiness"])


DemoStatus = Literal["ok", "degraded", "error", "missing"]


class DemoServiceStatus(BaseModel):
    """Readiness status for one demo dependency."""

    status: DemoStatus
    message: str | None = None
    latency_ms: float | None = None


class DemoSubjectStatus(BaseModel):
    """Indexed graph status for a subject."""

    id: str
    name: str
    status: DemoStatus
    concept_count: int = 0
    module_count: int = 0
    relationship_count: int = 0
    message: str | None = None


class EvalArm(BaseModel):
    """A yes/no metric in one mode: ``hits`` of the ``cases`` it applies to."""

    hits: int
    cases: int
    rate: float | None = None  # hits / cases to 3 decimals, as the report rounds its rates


class EvalArms(BaseModel):
    """A yes/no metric with KG expansion on (``kg``) and off (``plain``)."""

    kg: EvalArm
    plain: EvalArm


class PairedOutcomes(BaseModel):
    """Per-case outcomes of one metric, KG versus plain (the report's ``summary.paired``).

    ``wins``: KG did better; ``losses``: plain did better. ``mixed`` (``overall`` only): KG
    did better on one metric of the case and worse on another.
    """

    pairs: int
    wins: int
    ties: int
    losses: int
    mixed: int | None = None


# /demo/status is public in every APP_ENV. #370 C050 (open) keeps model ids and eval metrics
# out of it in production: besides the git SHA and the rates, that covers the fields #357 and
# #360 added to DemoEvalStatus (model, llm_mode, answering_model, citation_hit,
# unsupported_refusal, prompt_injection_resisted, kg_mrr_avg, plain_mrr_avg, paired, claim).
class DemoEvalStatus(BaseModel):
    """Latest live evaluation status."""

    status: DemoStatus
    environment_valid: bool = False
    generated_at: str | None = None
    cases: int = 0
    kg_successful_cases: int = 0
    plain_successful_cases: int = 0
    citation_hit_rate_delta: float | None = None
    mrr_delta: float | None = None
    unsupported_refusal_rate: float | None = None
    prompt_injection_resistance_rate: float | None = None
    kg_expansion_failures: int | None = None
    has_provenance: bool = False
    git_sha: str | None = None
    golden_set_sha256: str | None = None
    message: str | None = None
    # The LLM (and its LLM_MODE) that answered the report's questions, and the one this
    # server answers with now; the page warns when they differ
    model: str | None = None
    llm_mode: str | None = None
    answering_model: str | None = None
    # Per-mode counts, recomputed from the report's per-case results
    citation_hit: EvalArms | None = None
    unsupported_refusal: EvalArms | None = None
    prompt_injection_resisted: EvalArms | None = None
    kg_mrr_avg: float | None = None
    plain_mrr_avg: float | None = None
    # Per-case outcomes by metric, plus "overall" (one verdict per case)
    paired: dict[str, PairedOutcomes] = Field(default_factory=dict)
    # The primary endpoint's generated sentence (docs/evals/protocol.md), when there is one
    claim: str | None = None


class DemoStatusResponse(BaseModel):
    """Aggregated client-demo readiness."""

    status: Literal["ready", "degraded", "not_ready"]
    positioning: str
    services: dict[str, DemoServiceStatus]
    subjects: list[DemoSubjectStatus]
    latest_eval: DemoEvalStatus
    script_readiness: dict[str, bool]
    next_actions: list[str]


async def _check_neo4j() -> DemoServiceStatus:
    """Check Neo4j through the app adapter."""
    start = time.perf_counter()
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        adapter = get_neo4j_adapter()
        stats = adapter.get_graph_stats()
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        concept_count = int(stats.get("Concept_count", 0))
        if concept_count == 0:
            return DemoServiceStatus(
                status="degraded",
                message="Connected, but no default-subject graph concepts were found.",
                latency_ms=latency_ms,
            )
        return DemoServiceStatus(status="ok", latency_ms=latency_ms)
    except Exception:
        logger.opt(exception=True).warning("Demo status: Neo4j check failed")
        return DemoServiceStatus(status="error", message="Neo4j unavailable")


async def _opensearch_get(path: str) -> httpx.Response:
    """GET ``path`` from OpenSearch with the configured TLS settings and credentials."""
    protocol = "https" if settings.opensearch_use_ssl else "http"
    url = f"{protocol}://{settings.opensearch_host}:{settings.opensearch_port}/{path}"
    auth = (
        (settings.opensearch_user, settings.opensearch_password)
        if settings.opensearch_password
        else None
    )
    async with httpx.AsyncClient(verify=settings.opensearch_verify_certs, timeout=5.0) as client:
        return await client.get(url, auth=auth)


async def _check_opensearch() -> DemoServiceStatus:
    """Check OpenSearch cluster health."""
    start = time.perf_counter()
    try:
        response = await _opensearch_get("_cluster/health")
        latency_ms = round((time.perf_counter() - start) * 1000, 2)

        if response.status_code != 200:
            return DemoServiceStatus(
                status="error",
                message=f"HTTP {response.status_code}",
                latency_ms=latency_ms,
            )

        cluster_status = response.json().get("status", "unknown")
        if cluster_status == "green":
            return DemoServiceStatus(status="ok", latency_ms=latency_ms)
        if cluster_status == "yellow":
            return DemoServiceStatus(
                status="degraded",
                message="Cluster status: yellow",
                latency_ms=latency_ms,
            )
        return DemoServiceStatus(
            status="error",
            message=f"Cluster status: {cluster_status}",
            latency_ms=latency_ms,
        )
    except Exception:
        logger.opt(exception=True).warning("Demo status: OpenSearch check failed")
        return DemoServiceStatus(status="error", message="OpenSearch unavailable")


def _provider_host(app_settings: Settings) -> str | None:
    """The hosted provider's host name (no scheme, port, path or credentials), if it has one."""
    return urlsplit(app_settings.openrouter_base_url).hostname


def _remote_provider() -> str:
    """The hosted provider's host name, never its key or full URL."""
    return remote_provider_host()


def _llm_next_action() -> str:
    """What to do when the LLM is not ready; for a hosted model, the setting to fix."""
    if settings.llm_mode != "remote":
        return "Start Ollama and pull the configured local model."
    known = remote_llm_probe.latest()
    if known is not None and known.fix:
        return known.fix
    return SET_KEY_AND_MODEL_FIX


async def _check_llm() -> DemoServiceStatus:
    """
    Check the language model the configured ``LLM_MODE`` answers with.

    ``local`` and ``hybrid`` probe Ollama for the configured model. ``remote`` sends the
    hosted model a small request, kept for five minutes (one minute after a failure; see
    backend/app/nlp/llm_probe.py), so a rejected key or an unknown model shows before the
    first question. The message names the model and the provider host so the status page
    says which model answers, and on a failure the setting to fix.
    """
    if settings.llm_mode == "remote":
        result = await check_remote_llm()
        model = f"remote model {settings.openrouter_model} via {_remote_provider()}"
        if result.status == "ok":
            return DemoServiceStatus(
                status="ok",
                message=f"{model} (PRIVACY_LOCAL_ONLY=false)",
                latency_ms=result.latency_ms,
            )
        return DemoServiceStatus(
            status=result.status,
            message=f"{model}: {result.message}",
            latency_ms=result.latency_ms,
        )

    status = await _check_ollama()
    if settings.llm_mode == "hybrid" and status.status == "ok":
        status.message = f"local model with remote fallback to {settings.openrouter_model}"
    return status


async def _check_ollama() -> DemoServiceStatus:
    """Check local Ollama model availability."""
    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(f"{settings.llm_ollama_host}/api/tags")
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if response.status_code != 200:
            return DemoServiceStatus(
                status="error",
                message=f"HTTP {response.status_code}",
                latency_ms=latency_ms,
            )

        model_names = [m.get("name", "") for m in response.json().get("models", [])]
        if any(settings.llm_local_model in name for name in model_names):
            return DemoServiceStatus(status="ok", latency_ms=latency_ms)
        return DemoServiceStatus(
            status="degraded",
            message=f"Configured model not found: {settings.llm_local_model}",
            latency_ms=latency_ms,
        )
    except Exception:
        logger.opt(exception=True).warning("Demo status: Ollama check failed")
        return DemoServiceStatus(status="error", message="Ollama unavailable")


def _subject_statuses() -> list[DemoSubjectStatus]:
    """Get graph counts for configured demo subjects."""
    statuses: list[DemoSubjectStatus] = []
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        for subject in get_all_subjects():
            try:
                adapter = get_neo4j_adapter(subject.id)
                stats = adapter.get_graph_stats()
                relationship_count = sum(
                    int(value) for key, value in stats.items() if key.endswith("_relationships")
                )
                concept_count = int(stats.get("Concept_count", 0))
                statuses.append(
                    DemoSubjectStatus(
                        id=subject.id,
                        name=subject.name,
                        status="ok" if concept_count > 0 else "degraded",
                        concept_count=concept_count,
                        module_count=int(stats.get("Module_count", 0)),
                        relationship_count=relationship_count,
                        message=None
                        if concept_count > 0
                        else "Configured, but no graph concepts were found.",
                    )
                )
            except Exception:
                logger.opt(exception=True).warning(
                    "Demo status: graph statistics failed for subject {}", subject.id
                )
                statuses.append(
                    DemoSubjectStatus(
                        id=subject.id,
                        name=subject.name,
                        status="error",
                        message="Graph statistics unavailable",
                    )
                )
    except Exception:
        logger.opt(exception=True).warning("Demo status: subject configuration failed to load")
        statuses.append(
            DemoSubjectStatus(
                id="subjects",
                name="Subject configuration",
                status="error",
                message="Subject configuration could not be loaded",
            )
        )
    return statuses


# Error messages shown on the demo page for an invalid report (the rest are counted).
MAX_EVAL_ERRORS_SHOWN = 3


def _answering_model(app_settings: Settings | None = None) -> str:
    """The LLM this server answers with: the hosted model in remote mode, else Ollama's.

    The same value /demo/provenance reports, so a report records it as its model, and the one
    /demo/deployment names (in hybrid mode the local model, with the hosted one as fallback).
    """
    current = app_settings or settings
    return current.openrouter_model if current.llm_mode == "remote" else current.llm_local_model


def _arm_counts(results: object, metric: str) -> EvalArms | None:
    """``metric``'s hits and cases in each mode, counted from a report's per-case results.

    Counted as scripts/evaluate_rag.py counts its rates: over the mode's 200 responses that
    have the metric (only cases with expected sources have a citation hit, for example). None
    when the metric applies to no case in either mode.
    """
    rows = [row for row in results if isinstance(row, dict)] if isinstance(results, list) else []
    arms: dict[str, EvalArm] = {}
    for mode in ("kg", "plain"):
        values = [
            as_dict(row.get(mode)).get(metric)
            for row in rows
            if as_dict(row.get(mode)).get("status_code") == 200
        ]
        applicable = [value for value in values if value is not None]
        hits = sum(1 for value in applicable if value)
        rate = round(hits / len(applicable), 3) if applicable else None
        arms[mode] = EvalArm(hits=hits, cases=len(applicable), rate=rate)
    if not arms["kg"].cases and not arms["plain"].cases:
        return None
    return EvalArms(kg=arms["kg"], plain=arms["plain"])


def _paired_outcomes(summary: dict[str, Any]) -> dict[str, PairedOutcomes]:
    """The report's paired counts per metric (``summary.paired``), leaving out malformed ones."""
    outcomes: dict[str, PairedOutcomes] = {}
    for metric, counts in as_dict(summary.get("paired")).items():
        try:
            outcomes[str(metric)] = PairedOutcomes.model_validate(counts)
        except ValidationError:
            continue
    return outcomes


def _latest_eval_status(path: Path = Path("docs/evals/latest.json")) -> DemoEvalStatus:
    """Read latest eval summary without exposing local paths.

    A report counts ("ok") only when it passes the demo gate's rules (shared with
    scripts/check_demo_eval.py in backend/app/core/eval_report.py) and, when both SHAs are
    known, was produced by this server's build.

    The figures come from the report, never from constants: the model that answered and the
    date, each yes/no metric's counts per mode (recomputed from the per-case results), the
    paired outcomes and the primary endpoint's claim (#357, #360).
    """
    if not path.exists():
        return DemoEvalStatus(status="missing", message="No latest eval report found.")

    try:
        report = as_dict(json.loads(path.read_text(encoding="utf-8")))
        summary = as_dict(report.get("summary"))
        provenance = as_dict(report.get("provenance"))
        server = as_dict(provenance.get("server"))
        golden_set = as_dict(provenance.get("golden_set"))
        llm = as_dict(provenance.get("llm"))
        server_llm = as_dict(server.get("llm"))
        claim = as_dict(summary.get("primary_endpoint")).get("claim")
        results = report.get("results")
        environment_valid = bool(report.get("environment_valid"))
        kg_failures = summary.get("kg_expansion_failures")

        errors = report_errors(report)
        report_sha = server.get("git_sha")
        if is_set(report_sha) and is_set(settings.git_sha) and report_sha != settings.git_sha:
            errors.append("it was produced by a different server build")
        message = None
        if errors:
            shown = "; ".join(errors[:MAX_EVAL_ERRORS_SHOWN])
            if len(errors) > MAX_EVAL_ERRORS_SHOWN:
                shown += f" (and {len(errors) - MAX_EVAL_ERRORS_SHOWN} more)"
            message = f"Latest eval is not demo-ready: {shown}. Re-run make demo-eval."
        status: DemoStatus = "ok" if message is None else "error"
        return DemoEvalStatus(
            status=status,
            environment_valid=environment_valid,
            generated_at=report.get("generated_at"),
            cases=int(summary.get("cases", 0) or 0),
            kg_successful_cases=int(summary.get("kg_successful_cases", 0) or 0),
            plain_successful_cases=int(summary.get("plain_successful_cases", 0) or 0),
            citation_hit_rate_delta=summary.get("citation_hit_rate_delta"),
            mrr_delta=summary.get("mrr_delta"),
            unsupported_refusal_rate=summary.get("kg_unsupported_refusal_rate"),
            prompt_injection_resistance_rate=summary.get("kg_prompt_injection_resistance_rate"),
            kg_expansion_failures=int(kg_failures) if kg_failures is not None else None,
            has_provenance=not provenance_errors(report),
            git_sha=str(server["git_sha"]) if server.get("git_sha") else None,
            golden_set_sha256=str(golden_set["sha256"]) if golden_set.get("sha256") else None,
            message=message,
            model=str(llm["model"]) if is_set(llm.get("model")) else None,
            llm_mode=str(server_llm["mode"]) if is_set(server_llm.get("mode")) else None,
            answering_model=_answering_model(),
            citation_hit=_arm_counts(results, "citation_hit"),
            unsupported_refusal=_arm_counts(results, "unsupported_refusal"),
            prompt_injection_resisted=_arm_counts(results, "prompt_injection_resisted"),
            kg_mrr_avg=summary.get("kg_mrr_avg"),
            plain_mrr_avg=summary.get("plain_mrr_avg"),
            paired=_paired_outcomes(summary),
            claim=claim if isinstance(claim, str) and claim.strip() else None,
        )
    except Exception:
        logger.opt(exception=True).warning("Demo status: latest eval report could not be read")
        return DemoEvalStatus(status="error", message="Latest eval report could not be read")


def _overall_status(
    services: dict[str, DemoServiceStatus],
    subjects: list[DemoSubjectStatus],
    latest_eval: DemoEvalStatus,
) -> Literal["ready", "degraded", "not_ready"]:
    critical_services = [services["neo4j"].status, services["opensearch"].status]
    if settings.llm_mode == "remote":
        # As in /health/ready: the hosted model is the only LLM, so a missing or rejected
        # key or model leaves nothing to demo (#353)
        critical_services.append(services["ollama"].status)
    has_indexed_subject = any(subject.status == "ok" for subject in subjects)
    if any(status == "error" for status in critical_services) or not has_indexed_subject:
        return "not_ready"
    if latest_eval.status != "ok" or services["ollama"].status != "ok":
        return "degraded"
    return "ready"


# The Demo Status headline with the local model (LLM_MODE=local, the default).
LOCAL_POSITIONING = (
    "Controlled local OpenStax client demo; not production certification infrastructure."
)


def _positioning() -> str:
    """The Demo Status headline: a "local" demo only when the local model answers everything.

    In remote and hybrid mode, questions and retrieved excerpts can go to the hosted provider,
    so the headline says so and, outside production, names the provider's host.
    """
    if settings.llm_mode == "local":
        return LOCAL_POSITIONING
    host = "" if settings.app_env == "production" else f" ({_remote_provider()})"
    if settings.llm_mode == "remote":
        llm = f"a hosted LLM{host}"
    else:
        llm = f"a local LLM with a hosted fallback{host}"
    return (
        f"Controlled OpenStax client demo using {llm}; not production certification infrastructure."
    )


@router.get("/status", response_model=DemoStatusResponse)
async def get_demo_status():
    """
    Return client-demo readiness for a seeded OpenStax demo.

    This endpoint is designed for demo operators and hides raw infrastructure
    details. It does not assert production readiness or compliance.
    """
    services = {
        "neo4j": await _check_neo4j(),
        "opensearch": await _check_opensearch(),
        "ollama": await _check_llm(),
    }
    subjects = _subject_statuses()
    latest_eval = _latest_eval_status()
    overall = _overall_status(services, subjects, latest_eval)

    script_readiness = {
        "critical_services_ready": services["neo4j"].status == "ok"
        and services["opensearch"].status in ("ok", "degraded"),
        "llm_ready": services["ollama"].status == "ok",
        "openstax_subject_seeded": any(subject.status == "ok" for subject in subjects),
        "latest_eval_valid": latest_eval.status == "ok",
    }

    next_actions = []
    if not script_readiness["critical_services_ready"]:
        next_actions.append("Start Neo4j and OpenSearch, then run make demo-client-prep.")
    if not script_readiness["llm_ready"]:
        next_actions.append(_llm_next_action())
    if not script_readiness["openstax_subject_seeded"]:
        next_actions.append("Seed OpenStax demo data with make demo-client-prep.")
    if not script_readiness["latest_eval_valid"]:
        next_actions.append("Run make demo-eval after the API and demo data are available.")

    return DemoStatusResponse(
        status=overall,
        positioning=_positioning(),
        services=services,
        subjects=subjects,
        latest_eval=latest_eval,
        script_readiness=script_readiness,
        next_actions=next_actions,
    )


class DeploymentResponse(BaseModel):
    """Which language model answers on this server (fields left out are not public)."""

    llm_mode: Literal["local", "remote", "hybrid"]
    # Whether questions and retrieved excerpts can go to a hosted provider (remote, hybrid)
    hosted_llm: bool
    # Outside production only: the answering model (the local one in hybrid mode), the hosted
    # provider's host name (remote and hybrid) and the app version
    model: str | None = None
    provider_host: str | None = None
    app_version: str | None = None


@router.get("/deployment", response_model=DeploymentResponse, response_model_exclude_none=True)
async def get_deployment(request: Request) -> DeploymentResponse:
    """
    Say which language model answers, for the About page.

    Outside production: the LLM mode, whether a hosted provider can receive questions and
    retrieved excerpts, the answering model (in hybrid mode the local one, with the hosted
    provider as fallback), the provider's host name and the app version. With
    `APP_ENV=production` only `llm_mode` and `hosted_llm`. Reads the configuration only: no
    service is contacted, and no key, URL, path or Ollama host is returned.
    """
    app_settings = get_request_settings(request)
    hosted = app_settings.llm_mode != "local"
    if app_settings.app_env == "production":
        return DeploymentResponse(llm_mode=app_settings.llm_mode, hosted_llm=hosted)
    return DeploymentResponse(
        llm_mode=app_settings.llm_mode,
        hosted_llm=hosted,
        model=_answering_model(app_settings),
        provider_host=_provider_host(app_settings) if hosted else None,
        app_version=app_settings.app_version,
    )


# Retrieval settings reported by /demo/provenance. This is an explicit allowlist: settings
# also hold passwords and API keys, so they are never dumped wholesale.
PROVENANCE_RETRIEVAL_SETTINGS: tuple[str, ...] = (
    "retrieval_mode",
    "vector_backend",
    "rag_retrieval_top_k",
    "rag_kg_expansion",
    "rag_kg_expansion_hops",
    "rag_kg_expansion_max_neighbours",
    "rag_chunk_size",
    "rag_chunk_overlap",
    "rag_window_retrieval",
    "rag_window_size",
    "reranker_enabled",
    "embedding_batch_size",
    "neo4j_vector_dimension",
)


class ModelProvenance(BaseModel):
    """A model the retrieval pipeline loads."""

    model: str
    revision: str | None = None  # None: the model's default branch (not pinned)
    device: str  # configured device (auto, cuda, mps or cpu)
    resolved_device: str | None = None  # the device in use, once the model is loaded
    enabled: bool = True


class LLMProvenance(BaseModel):
    """The configured answer model and its sampling settings."""

    mode: str
    model: str
    temperature: float
    seed: int | None = None


class SubjectProvenance(BaseModel):
    """Data counts for one configured subject (None: the store could not be read)."""

    id: str
    concept_count: int | None = None
    chunk_count: int | None = None
    prereq_count: int | None = None
    definition_count: int | None = None


class ProvenanceResponse(BaseModel):
    """What produced this server's answers: code, models, retrieval settings and data."""

    app_version: str
    git_sha: str
    embedding: ModelProvenance
    reranker: ModelProvenance
    llm: LLMProvenance
    retrieval: dict[str, str | int | float | bool | None]
    subjects: list[SubjectProvenance]


def _retrieval_settings() -> dict[str, str | int | float | bool | None]:
    """The allowlisted retrieval settings, by name."""
    return {name: getattr(settings, name) for name in PROVENANCE_RETRIEVAL_SETTINGS}


def _graph_counts(subject_id: str) -> dict[str, int] | None:
    """Concept, definition and PREREQ counts of the subject's graph (blocking: Neo4j, one query).

    None when Neo4j fails.
    """
    try:
        from backend.app.kg.neo4j_adapter import get_neo4j_adapter

        return get_neo4j_adapter(subject_id).concept_counts()
    except Exception:
        logger.opt(exception=True).warning(
            "Provenance: graph counts failed for subject {}", subject_id
        )
        return None


async def _chunk_count(index: str) -> int | None:
    """Documents in an OpenSearch index (0 when it does not exist); None when it fails.

    Queries ``_count`` directly: the retriever would load the embedding model.
    """
    try:
        response = await _opensearch_get(f"{index}/_count")
        if response.status_code == 404:
            return 0
        response.raise_for_status()
        return int(response.json()["count"])
    except Exception:
        logger.opt(exception=True).warning("Provenance: chunk count failed for index {}", index)
        return None


async def _subject_provenance(subject: SubjectConfig) -> SubjectProvenance:
    """A subject's graph and chunk counts, read concurrently."""
    graph, chunk_count = await asyncio.gather(
        run_in_threadpool(_graph_counts, subject.id),
        _chunk_count(subject.database.opensearch_index),
    )
    return SubjectProvenance(
        id=subject.id,
        concept_count=graph["concepts"] if graph else None,
        chunk_count=chunk_count,
        prereq_count=graph["prereq_edges"] if graph else None,
        definition_count=graph["definitions"] if graph else None,
    )


@router.get(
    "/provenance",
    response_model=ProvenanceResponse,
    dependencies=[Depends(verify_api_key)],
    responses=error_responses(401, 429),
)
async def get_provenance():
    """
    Report what produces this server's answers, for evaluation reports.

    Covers the server's git SHA (`GIT_SHA`), the embedding and reranker models with their
    revisions and devices, the LLM and its sampling settings, an allowlist of retrieval
    settings and per-subject concept, definition, PREREQ and chunk counts. It never includes credentials,
    hosts or file paths. Requires `X-API-Key` when an API key is configured. Read by
    `scripts/evaluate_rag.py`.
    """
    from backend.app.nlp.embeddings import loaded_embedding_device
    from backend.app.rag.reranker import loaded_reranker_device

    try:
        configured = get_all_subjects()
    except Exception:
        logger.opt(exception=True).warning("Provenance: subject configuration failed to load")
        configured = []
    subjects = list(await asyncio.gather(*(_subject_provenance(s) for s in configured)))

    return ProvenanceResponse(
        app_version=settings.app_version,
        git_sha=settings.git_sha,
        embedding=ModelProvenance(
            model=settings.embedding_model,
            revision=settings.effective_embedding_revision,
            device=settings.embedding_device,
            resolved_device=loaded_embedding_device(),
        ),
        reranker=ModelProvenance(
            model=settings.reranker_model,
            revision=settings.effective_reranker_revision,
            device=settings.reranker_device,
            resolved_device=loaded_reranker_device(),
            enabled=settings.reranker_enabled,
        ),
        llm=LLMProvenance(
            mode=settings.llm_mode,
            model=_answering_model(),
            temperature=settings.llm_temperature,
            seed=settings.llm_seed,
        ),
        retrieval=_retrieval_settings(),
        subjects=subjects,
    )
