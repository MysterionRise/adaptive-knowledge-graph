"""
Application settings and configuration.
"""

from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.app.core.privacy import (
    TRACING_ENV_VARS,
    disable_hf_telemetry,
    flag_is_on,
    is_cloud_model,
    ollama_host_problem,
)

# Before anything can import huggingface_hub (it reads the variable once, at import).
disable_hf_telemetry()

PRIVACY_LLM_MODE_ERROR = (
    "PRIVACY_LOCAL_ONLY=true requires LLM_MODE=local "
    "(set LLM_MODE=local or PRIVACY_LOCAL_ONLY=false)"
)
PRIVACY_TRACING_ERROR = (
    "PRIVACY_LOCAL_ONLY=true refuses LangSmith tracing, which would send questions and "
    "textbook context to LangSmith (unset {names} or set PRIVACY_LOCAL_ONLY=false)"
)
PRIVACY_OLLAMA_HOST_ERROR = (
    "PRIVACY_LOCAL_ONLY=true requires a local Ollama: {problem} (point LLM_OLLAMA_HOST at "
    "localhost, the Compose service, host.docker.internal or a loopback/private IP address, "
    "or set PRIVACY_LOCAL_ONLY=false)"
)
PRIVACY_CLOUD_MODEL_ERROR = (
    "PRIVACY_LOCAL_ONLY=true refuses Ollama cloud models, which run on ollama.com: "
    "LLM_LOCAL_MODEL={model!r} (choose a local model or set PRIVACY_LOCAL_ONLY=false)"
)


# Hugging Face commits the default models load unless a revision is configured (#71), so an
# upstream update cannot silently change the vectors in an existing index. Keyed by model:
# a different EMBEDDING_MODEL is never pinned to this commit. "main" follows the branch.
PINNED_MODEL_REVISIONS: dict[str, str] = {
    "BAAI/bge-m3": "5617a9f61b028005a4858fdac845db406aefb181",
}


def model_revision(model: str, configured: str | None) -> str | None:
    """The revision to load: the configured one, else the model's pinned commit, if any."""
    return configured or PINNED_MODEL_REVISIONS.get(model)


def _package_version() -> str:
    """Installed package version: the single source of truth for ``app_version``."""
    try:
        return version("adaptive-knowledge-graph")
    except PackageNotFoundError:  # a source tree that was never installed
        return "0.0.0+unknown"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Adaptive Knowledge Graph"
    app_version: str = Field(default_factory=_package_version)
    # "production" refuses to start without API_KEY and hides the API docs by default;
    # "development" allows the keyless local quickstart (with a startup warning).
    app_env: Literal["development", "production"] = "development"
    # /docs, /redoc and /openapi.json. Unset or empty: on in development, off in production.
    api_docs_enabled: bool | None = None
    debug: bool = False
    log_level: str = "INFO"
    # Commit the server runs, reported by /api/v1/demo/provenance. Set at launch or build time
    # (make run-api and scripts/compose.sh pass `git rev-parse HEAD`).
    git_sha: str = "unknown"

    @field_validator("git_sha", mode="before")
    @classmethod
    def _empty_git_sha_means_unknown(cls, value: object) -> object:
        return (
            "unknown" if value is None or (isinstance(value, str) and not value.strip()) else value
        )

    @field_validator("api_docs_enabled", mode="before")
    @classmethod
    def _empty_docs_flag_means_unset(cls, value: object) -> object:
        """``API_DOCS_ENABLED=`` (empty, as in a copied .env) falls back to the APP_ENV default."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator(
        "llm_seed", "embedding_model_revision", "reranker_model_revision", mode="before"
    )
    @classmethod
    def _empty_optional_means_unset(cls, value: object) -> object:
        """An empty value (``LLM_SEED=`` in a copied .env) means unset."""
        return None if isinstance(value, str) and not value.strip() else value

    # API
    api_prefix: str = "/api/v1"
    api_key: str = ""  # Set via API_KEY env var for authentication

    # Rate Limiting (per client; per-route limits are read when the route modules are imported)
    rate_limit_enabled: bool = True
    # Every endpoint except health checks, per client and endpoint, counted before auth
    rate_limit_default: str = "100/minute"
    rate_limit_ask: str = "10/minute"  # /ask and /ask/stream
    rate_limit_quiz: str = "5/minute"  # /quiz/generate and /quiz/generate-adaptive
    rate_limit_graph: str = "30/minute"  # /graph/stats and /graph/data
    rate_limit_graph_query: str = "10/minute"  # /graph/query (LLM-generated Cypher)
    rate_limit_student_write: str = "30/minute"  # /student/mastery and /student/reset
    rate_limit_recommendations: str = "10/minute"  # /quiz/recommendations (KG + LLM calls)

    # Neo4j
    neo4j_uri: str = Field(default="bolt://localhost:7687")
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    neo4j_database: str = "neo4j"
    # Driver limits for getting a connection (#352): the TCP connect, and the whole acquisition
    # of a pooled or new connection (Bolt handshake and login included). The driver has no
    # client-side read timeout, so neither bounds a query on an open connection.
    neo4j_connection_timeout_seconds: float = Field(default=5.0, gt=0)
    neo4j_connection_acquisition_timeout_seconds: float = Field(default=10.0, gt=0)

    # OpenSearch
    opensearch_host: str = "localhost"
    opensearch_port: int = 9200
    opensearch_index: str = Field(
        default="textbook_chunks",
        description=(
            "Legacy single-subject index name, read only by scripts/migrate_to_multisubject.py. "
            "The API uses the per-subject indices from config/subjects.yaml."
        ),
    )
    opensearch_number_of_replicas: int = Field(
        default=0,
        ge=0,
        description=(
            "Replicas for newly created chunk indices. 0 keeps a single-node cluster green; "
            "raise it on multi-node clusters."
        ),
    )
    opensearch_use_ssl: bool = False
    opensearch_verify_certs: bool = True
    opensearch_user: str = "admin"
    opensearch_password: str = ""  # Set via OPENSEARCH_PASSWORD env var

    # LLM Configuration
    llm_mode: Literal["local", "remote", "hybrid"] = Field(
        default="local",
        description=(
            "local = Ollama only; remote = OpenRouter only; hybrid = Ollama with OpenRouter "
            "fallback. remote and hybrid require PRIVACY_LOCAL_ONLY=false."
        ),
    )
    llm_ollama_host: str = "http://localhost:11434"
    llm_local_model: str = "llama3.1:8b-instruct-q4_K_M"
    llm_temperature: float = 0.1
    # Sampling seed sent to Ollama (options.seed); unset lets Ollama pick one per request.
    # Evaluations use LLM_TEMPERATURE=0 with a fixed LLM_SEED (docs/evals/README.md).
    llm_seed: int | None = None
    llm_timeout: int = 60  # Non-streaming timeout (seconds)
    llm_stream_timeout: int = 120  # Streaming timeout (seconds)
    llm_retry_attempts: int = 3  # Max retries for non-streaming calls
    llm_retry_min_wait: float = 1.0  # Min backoff (seconds)
    llm_retry_max_wait: float = 10.0  # Max backoff (seconds)

    # OpenRouter (remote provider; never called while PRIVACY_LOCAL_ONLY=true)
    openrouter_api_key: str = ""
    openrouter_model: str = "mistralai/mixtral-8x7b-instruct"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_verify_ssl: bool = True
    # False leaves `temperature` out of every remote request (answers, quizzes, recommendations
    # and graph queries), so the provider applies the model's default. Claude 5.x models on
    # Anthropic's OpenAI-compatible endpoint reject any other value with HTTP 400.
    openrouter_send_temperature: bool = True

    # Embeddings
    embedding_model: str = "BAAI/bge-m3"
    # Hugging Face revision (commit, tag or branch). Unset: the commit in PINNED_MODEL_REVISIONS
    # for a pinned model (BGE-M3), else the default branch; "main" follows the branch.
    embedding_model_revision: str | None = None
    embedding_device: str = Field(
        default="auto",
        description="auto (CUDA, then Apple MPS, then CPU), cuda, mps or cpu.",
    )
    embedding_batch_size: int = 32

    # Reranker
    reranker_enabled: bool = False
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_model_revision: str | None = None
    reranker_device: str = Field(
        default="cuda",
        description="auto, cuda, mps or cpu; an unavailable accelerator falls back to CPU.",
    )

    # RAG
    rag_chunk_size: int = 512
    rag_chunk_overlap: int = 128
    rag_retrieval_top_k: int = 20
    rag_kg_expansion: bool = True
    rag_kg_expansion_hops: int = 1
    # Graph neighbours of the recognised concepts added to the keyword (BM25) channel per
    # question (#282). 0, the default, uses only the concepts recognised in the question: on
    # the v0.3.0 golden set every neighbour budget tried lowered citation hits.
    rag_kg_expansion_max_neighbours: int = 0
    # How long each Neo4j call of KG expansion may take (#352): connecting, loading a subject's
    # concept names, each neighbour lookup. Past it the call counts as failed, the request makes
    # no further graph calls and continues without the graph (kg_expansion_status "failed").
    rag_kg_expansion_timeout_seconds: float = Field(default=4.0, gt=0)

    # Retrieval mode for OpenSearch: "knn" (vector only) or "hybrid" (BM25 + kNN with RRF)
    retrieval_mode: Literal["knn", "hybrid"] = "hybrid"

    vector_backend: Literal["opensearch", "neo4j", "hybrid"] = Field(
        default="opensearch",
        description=(
            "Chunks are always retrieved from OpenSearch. 'neo4j' or 'hybrid' additionally "
            "turns on window retrieval over Neo4j Chunk nodes linked by NEXT relationships "
            "(created by scripts/migrate_to_enterprise.py). 'opensearch' (default) keeps "
            "window retrieval off."
        ),
    )

    # Neo4j vector index (created by scripts/create_neo4j_indexes.py)
    neo4j_vector_index_name: str = "chunk_embeddings"
    neo4j_vector_dimension: int = 1024  # BGE-M3 dimension

    # Window retrieval (opt-in, see vector_backend)
    rag_window_retrieval: bool = Field(
        default=True,
        description=(
            "Allow /ask to add the neighbouring chunks of each hit (NEXT relationships). "
            "Opt-in: it only runs when VECTOR_BACKEND is neo4j or hybrid and the request "
            "keeps use_window_retrieval=true."
        ),
    )
    rag_window_size: int = Field(
        default=1,
        ge=0,
        description=(
            "Default number of chunks to add before and after each hit when window "
            "retrieval runs; 0 returns only the hits."
        ),
    )

    # Student Model
    student_bkt_enabled: bool = True
    student_initial_mastery: float = 0.3
    student_profiles_db: str = Field(
        default="data/processed/student_profiles.sqlite3",
        description="SQLite database file that stores learner profiles.",
    )
    student_validate_concepts: bool = Field(
        default=False,
        description=(
            "Reject mastery updates for concepts that are not in the subject's knowledge "
            "graph. Opt-in until the quiz topics offered by the frontend are aligned with "
            "knowledge-graph concept names."
        ),
    )

    # Quiz generation
    quiz_topic_min_term_coverage: float = Field(
        default=0.75,
        gt=0.0,
        le=1.0,
        description=(
            "Share of a quiz topic's content words (articles, conjunctions, prepositions, "
            "question words and auxiliaries left out) that a retrieved passage must contain, "
            "in its text, section or module title, to be used for the quiz; rounded up. 0.75 "
            "needs every word of a topic of up to three words and allows one missing word "
            "from four. At 0.5, 'Laffer Curve' would accept a passage on indifference curves."
        ),
    )

    # CORS (comma-separated lists; production refuses "*")
    cors_origins: str = "http://localhost:3000,http://localhost:3001"
    cors_allow_methods: str = "GET,POST,OPTIONS"
    cors_allow_headers: str = "Content-Type,X-API-Key,X-Request-ID"
    # Rate-limit by the right-most X-Forwarded-For hop; enable only behind a reverse proxy
    # that appends the client address.
    trust_proxy_headers: bool = False

    # Privacy & Compliance
    privacy_local_only: bool = Field(
        default=True,
        description=(
            "Keep questions, textbook context and usage data on this machine or network. "
            "Requires LLM_MODE=local, a loopback or private LLM_OLLAMA_HOST and a non-cloud "
            "LLM_LOCAL_MODEL, and refuses LangSmith tracing; anything else fails at startup. "
            "The API also runs the Hugging Face Hub offline once its models are cached."
        ),
    )
    # LangSmith/LangChain tracing switches, read only to refuse them while
    # PRIVACY_LOCAL_ONLY=true (declared so values in .env are seen, not only the environment).
    langsmith_tracing: str = ""
    langsmith_tracing_v2: str = ""
    langchain_tracing: str = ""
    langchain_tracing_v2: str = ""
    attribution_openstax: str = (
        "Content adapted from OpenStax (various), "
        "licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"
    )

    # Data paths
    data_raw_dir: str = "data/raw"
    data_processed_dir: str = "data/processed"
    data_books_jsonl: str = "data/processed/books.jsonl"  # read by scripts/normalize_book.py

    @property
    def effective_embedding_revision(self) -> str | None:
        """The revision the embedding model loads (see ``model_revision``)."""
        return model_revision(self.embedding_model, self.embedding_model_revision)

    @property
    def effective_reranker_revision(self) -> str | None:
        """The revision the reranker loads (see ``model_revision``)."""
        return model_revision(self.reranker_model, self.reranker_model_revision)

    @property
    def remote_llm_allowed(self) -> bool:
        """Whether this configuration may send prompts to a remote LLM provider."""
        return not self.privacy_local_only and self.llm_mode != "local"

    @model_validator(mode="after")
    def _enforce_privacy_local_only(self) -> "Settings":
        """Fail fast on anything PRIVACY_LOCAL_ONLY forbids.

        A remote-capable LLM mode, LangSmith tracing, an Ollama host that is not loopback
        or private, and Ollama cloud models. A host name outside the built-in list is
        resolved once, here, and must resolve only to loopback or private addresses.
        """
        if not self.privacy_local_only:
            return self
        problems = []
        if self.llm_mode != "local":
            problems.append(PRIVACY_LLM_MODE_ERROR)
        tracing = [name for name in TRACING_ENV_VARS if flag_is_on(getattr(self, name.lower()))]
        if tracing:
            problems.append(PRIVACY_TRACING_ERROR.format(names=", ".join(tracing)))
        host_problem = ollama_host_problem(self.llm_ollama_host)
        if host_problem:
            problems.append(PRIVACY_OLLAMA_HOST_ERROR.format(problem=host_problem))
        if is_cloud_model(self.llm_local_model):
            problems.append(PRIVACY_CLOUD_MODEL_ERROR.format(model=self.llm_local_model))
        if problems:
            raise ValueError("; ".join(problems))
        return self


# Global settings instance
settings = Settings()
