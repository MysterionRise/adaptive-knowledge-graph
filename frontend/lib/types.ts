/**
 * Type definitions for the Adaptive Knowledge Graph application.
 * These types mirror the backend API payloads.
 */

/**
 * Graph statistics response from the backend.
 */
export interface GraphStats {
  concept_count: number;
  module_count: number;
  relationship_count: number;
}

/**
 * Request payload for asking a question.
 */
export interface QuestionRequest {
  question: string;
  use_kg_expansion?: boolean;
  top_k?: number;
}

/**
 * A retrieved chunk cited by `/ask` and `/ask/stream`.
 */
export interface Source {
  /**
   * The chunk's id; Compare matches the two answers' sources by it. Null for a chunk without
   * one (window retrieval merges chunks), absent from older backends.
   */
  id?: string | null;
  /** Preview of the chunk text (first 200 characters). */
  text: string;
  /** "<chapter> - <section>", or the section alone outside chapters. */
  module_title?: string | null;
  /** Chapter title; null for the preface and appendices. */
  chapter?: string | null;
  /** Section (module) title. */
  section?: string | null;
  score?: number;
}

/**
 * What KG expansion did for a request: concepts added (`ok`), none matched (`empty`),
 * a graph error forced plain retrieval (`failed`), or expansion was off (`disabled`).
 */
export type KGExpansionStatus = 'ok' | 'empty' | 'failed' | 'disabled';

/**
 * Response from the Q&A endpoint.
 */
export interface QuestionResponse {
  question: string;
  answer: string;
  sources: Source[];
  /** Graph concepts added to the keyword search: the ones recognised in the question. */
  expanded_concepts?: string[] | null;
  /** Their graph neighbours, not searched; omitted by backends older than v0.4.0. */
  related_concepts?: string[] | null;
  /** Sent since v0.3.0, the first tagged release. Only older, untagged builds omit it. */
  kg_expansion_status?: KGExpansionStatus;
  retrieved_count: number;
  /** Chunks after window expansion; null when window retrieval is off. */
  window_expanded_count?: number | null;
  model: string;
  attribution: string;
}

/**
 * First event of the `/ask/stream` server-sent-event response.
 */
export interface StreamMetadata {
  type: 'metadata';
  sources?: Source[];
  expanded_concepts?: string[] | null;
  related_concepts?: string[] | null;
  kg_expansion_status?: KGExpansionStatus;
  retrieved_count?: number;
  window_expanded_count?: number | null;
  model?: string;
  attribution?: string;
}

/**
 * Concept node data for graph visualization.
 */
export interface ConceptNode {
  data: {
    id: string;
    label: string;
    importance: number;
    chapter?: string;
  };
}

/**
 * Relationship edge data for graph visualization.
 */
export interface ConceptEdge {
  data: {
    id: string;
    source: string;
    target: string;
    type: string;
    label: string;
  };
}

/**
 * Graph data response for visualization.
 */
export interface GraphData {
  nodes: ConceptNode[];
  edges: ConceptEdge[];
}

/**
 * Top concept data.
 */
export interface TopConcept {
  name: string;
  score: number;
  is_key_term?: boolean;
  frequency?: number;
}

export type DemoReadinessStatus = 'ok' | 'degraded' | 'error' | 'missing';

export interface DemoServiceStatus {
  status: DemoReadinessStatus;
  message?: string | null;
  latency_ms?: number | null;
}

export interface DemoSubjectStatus {
  id: string;
  name: string;
  status: DemoReadinessStatus;
  concept_count: number;
  module_count: number;
  relationship_count: number;
  message?: string | null;
}

/** A yes/no metric in one mode: `hits` of the `cases` it applies to. */
export interface EvalArm {
  hits: number;
  cases: number;
  /** `hits / cases` to 3 decimals; null without cases. */
  rate?: number | null;
}

/** A yes/no metric with KG expansion on (`kg`) and off (`plain`). */
export interface EvalArms {
  kg: EvalArm;
  plain: EvalArm;
}

/**
 * Per-case outcomes of one metric: `wins` where KG did better, `losses` where plain did.
 * `mixed` (overall only): better on one metric of the case and worse on another.
 */
export interface PairedOutcomes {
  pairs: number;
  wins: number;
  ties: number;
  losses: number;
  mixed?: number | null;
}

export interface DemoEvalStatus {
  status: DemoReadinessStatus;
  environment_valid: boolean;
  generated_at?: string | null;
  cases: number;
  kg_successful_cases: number;
  plain_successful_cases: number;
  citation_hit_rate_delta?: number | null;
  mrr_delta?: number | null;
  unsupported_refusal_rate?: number | null;
  prompt_injection_resistance_rate?: number | null;
  kg_expansion_failures?: number | null;
  /** Whether the report records what produced it (git SHA, golden-set hash, models). */
  has_provenance?: boolean;
  git_sha?: string | null;
  golden_set_sha256?: string | null;
  message?: string | null;
  /** The LLM that answered the evaluation's questions, and its LLM_MODE. */
  model?: string | null;
  llm_mode?: string | null;
  /** The LLM this server answers with now. */
  answering_model?: string | null;
  citation_hit?: EvalArms | null;
  unsupported_refusal?: EvalArms | null;
  prompt_injection_resisted?: EvalArms | null;
  kg_mrr_avg?: number | null;
  plain_mrr_avg?: number | null;
  /** Per-case outcomes by metric (`citation_hit`, `mrr`, ...), plus `overall`. */
  paired?: Record<string, PairedOutcomes>;
  /** The report's generated sentence for its primary endpoint, when it has one. */
  claim?: string | null;
}

export interface DemoStatusResponse {
  status: 'ready' | 'degraded' | 'not_ready';
  positioning: string;
  services: Record<string, DemoServiceStatus>;
  subjects: DemoSubjectStatus[];
  latest_eval: DemoEvalStatus;
  script_readiness: Record<string, boolean>;
  next_actions: string[];
}

/**
 * Which language model answers (`GET /demo/deployment`). With `APP_ENV=production` the server
 * sends only `llm_mode` and `hosted_llm`.
 */
export interface DeploymentResponse {
  /** `local`: Ollama only; `remote`: a hosted provider; `hybrid`: Ollama, hosted fallback. */
  llm_mode: 'local' | 'remote' | 'hybrid';
  /** Whether questions and retrieved excerpts can go to a hosted provider. */
  hosted_llm: boolean;
  /** The answering model (in hybrid mode the local one). */
  model?: string | null;
  /** Host name of the hosted provider (remote and hybrid). */
  provider_host?: string | null;
  app_version?: string | null;
}

/**
 * Subject summary for listing.
 */
export interface SubjectSummary {
  id: string;
  name: string;
  description: string;
  is_default: boolean;
  /**
   * Whether the subject's knowledge graph has data. Older backends omit the field, so a
   * missing value means "available".
   */
  available?: boolean;
}

/**
 * Subject list response.
 */
export interface SubjectListResponse {
  subjects: SubjectSummary[];
  default_subject: string;
}

/**
 * Subject theme for frontend styling.
 */
export interface SubjectTheme {
  subject_id: string;
  primary_color: string;
  secondary_color: string;
  accent_color: string;
  chapter_colors: Record<string, string>;
}

// =============================================================================
// Learning paths
// =============================================================================

/**
 * A prerequisite of the target concept, listed once. `depth` is the longest number of PREREQ
 * steps between the prerequisite and the target, within the requested depth (1 = direct
 * prerequisite only).
 */
export interface LearningPathConcept {
  id: string;
  name: string;
  importance: number;
  chapter?: string | null;
  depth: number;
}

/**
 * Response of `GET /learning-path/{concept}`. The target concept is not part of
 * `prerequisites`; `total_concepts` counts it.
 */
export interface LearningPathResponse {
  target_concept: string;
  prerequisites: LearningPathConcept[];
  total_concepts: number;
}

// =============================================================================
// Decision records
// =============================================================================

/** A JSON scalar: the only kind of value the mappings of a decision record hold. */
export type JsonScalar = string | number | boolean | null;

/** A graph edge the decision used, with where the edge came from. */
export interface EdgeUsePayload {
  source: string;
  target: string;
  relation: string;
  provenance: string;
}

/**
 * What a policy decided and every input it read. Mirrors `DecisionRecordPayload` in
 * `backend/app/ui_payloads/decisions.py`.
 */
export interface DecisionRecordPayload {
  /** Digest of the fields below except `decided_at`: equal records share it. */
  record_id: string;
  policy_id: string;
  policy_version: string;
  /** What the policy chose. */
  action: Record<string, JsonScalar>;
  /** The learner state the policy read, with the exact values (not rounded). */
  state_used: Record<string, JsonScalar>;
  /** The context fields the policy read. */
  context_used: Record<string, JsonScalar>;
  /** The graph edges the policy read. The OpenAPI schema does not require the field. */
  edges_used?: EdgeUsePayload[];
  /**
   * When the decision was taken: a date-time string with a UTC offset. Not part of the record
   * or of `record_id`.
   */
  decided_at: string;
}

// =============================================================================
// Quizzes
// =============================================================================

export type Difficulty = 'easy' | 'medium' | 'hard';

export interface QuizOption {
  id: string;
  text: string;
}

export interface QuizQuestion {
  id: string;
  text: string;
  options: QuizOption[];
  correct_option_id: string;
  explanation: string;
  source_chunk_id?: string | null;
  related_concept?: string | null;
  difficulty?: Difficulty | null;
  /** 0.0-1.0 heuristic difficulty. */
  difficulty_score?: number | null;
}

export interface Quiz {
  id: string;
  title: string;
  questions: QuizQuestion[];
  average_difficulty?: number | null;
}

/** Quiz generated for the learner's current mastery of the topic. */
export interface AdaptiveQuiz extends Quiz {
  student_mastery: number;
  target_difficulty: Difficulty;
  adapted: boolean;
  /**
   * The decision behind `target_difficulty`: the policy, its action and the inputs the policy
   * read. The backend may send null, and v0.3.0 does not send the field.
   */
  decision?: DecisionRecordPayload | null;
}

// =============================================================================
// Post-quiz recommendations
// =============================================================================

export interface QuizQuestionResult {
  question_id: string;
  related_concept: string;
  correct: boolean;
}

export interface RecommendationRequest {
  topic: string;
  question_results: QuizQuestionResult[];
  student_id?: string;
  subject?: string | null;
}

export interface ReadingMaterial {
  text: string;
  section?: string | null;
  module_title?: string | null;
  relevance_score?: number | null;
}

export interface ConceptRecommendation {
  name: string;
  importance?: number | null;
  mastery?: number | null;
  relationship_type?: string | null;
}

export interface RemediationBlock {
  concept: string;
  prerequisites: ConceptRecommendation[];
  reading_materials: ReadingMaterial[];
}

export interface AdvancementBlock {
  concept: string;
  advanced_topics: ConceptRecommendation[];
  deep_dive_content?: string | null;
}

export interface RecommendationResponse {
  /** "remediation", "advancement" or "mixed". */
  path_type: string;
  score_pct: number;
  remediation: RemediationBlock[];
  advancement: AdvancementBlock[];
  summary: string;
}

// =============================================================================
// Student profile
// =============================================================================

/**
 * The band of a concept, decided by the API (rule `mastered-v1`): "mastered" needs at least
 * 5 answers, at least 80% of them correct and a mastery level of at least 0.7.
 */
export type MasteryBand = 'mastered' | 'in_progress' | 'to_learn';

export interface MasteryUpdateResponse {
  concept: string;
  previous_mastery: number;
  new_mastery: number;
  target_difficulty: Difficulty;
  total_attempts: number;
  bkt_p_known?: number | null;
  /** Correct answers among `total_attempts` (absent from APIs before #350). */
  correct_attempts?: number;
  /** The concept's band after this answer (absent from APIs before #350). */
  mastery_band?: MasteryBand;
}

/** One concept of a learner profile: the estimate, the answers it rests on and the band. */
export interface ConceptProgress {
  mastery_level: number;
  attempts: number;
  correct_attempts: number;
  mastery_band: MasteryBand;
}

export interface StudentProfileResponse {
  student_id: string;
  overall_ability: number;
  mastery_levels: Record<string, number>;
  updated_at: string;
  /** Per tracked concept (absent from APIs before #350, which sent `mastery_levels` only). */
  concepts?: Record<string, ConceptProgress>;
}
