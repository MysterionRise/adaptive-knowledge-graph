/**
 * Hermetic Playwright fixtures: every request to the backend API (`/api/v1/**`) is answered
 * from the stubs below, so the e2e suite runs without the FastAPI backend, Neo4j, OpenSearch or
 * an LLM. The default data describes the US History subject (the app's default subject).
 *
 * Tests can replace a single endpoint with `api.on('POST /ask', handler)` and inspect the
 * requests the page sent with `api.calls('POST /ask')`. Any request that has no stub fails the
 * test, as does any uncaught error in the page.
 *
 * The learner endpoints keep state, like the API: profiles by `student_id` (`StudentProfiles`).
 * A test with several browser contexts gives each page `installApiMock(page, students)` with one
 * `StudentProfiles`, so the pages share one backend but not, unless they send the same id, one
 * learner.
 */
import { test as base, expect, type Page, type Request, type Route } from '@playwright/test';

export { expect };

export interface StubResponse {
  status?: number;
  /** Serialized as JSON. */
  json?: unknown;
  /** Raw body, e.g. a server-sent-events stream. */
  body?: string;
  contentType?: string;
}

export type StubHandler = (request: Request) => StubResponse | Promise<StubResponse>;

// ---------------------------------------------------------------------------
// Stub data
// ---------------------------------------------------------------------------

export const subjects = {
  subjects: [
    {
      id: 'us_history',
      name: 'US History',
      description: 'American History from colonial times to modern era',
      is_default: true,
      available: true,
    },
    {
      id: 'economics',
      name: 'Economics',
      description: 'Principles of economics covering micro and macroeconomics',
      is_default: false,
      available: true,
    },
    // Configured, but without knowledge-graph data yet
    {
      id: 'biology',
      name: 'Biology',
      description: 'Biology 2e and Concepts of Biology',
      is_default: false,
      available: false,
    },
    {
      id: 'world_history',
      name: 'World History',
      description: 'World History Volumes 1 and 2',
      is_default: false,
      available: false,
    },
  ],
  default_subject: 'us_history',
};

export const graphStats: Record<string, { concept_count: number; module_count: number; relationship_count: number }> = {
  us_history: { concept_count: 128, module_count: 42, relationship_count: 356 },
  economics: { concept_count: 87, module_count: 31, relationship_count: 204 },
};

export const topConcepts = [
  { name: 'American Revolution', score: 0.95 },
  { name: 'Constitution', score: 0.9 },
  { name: 'Civil War', score: 0.88 },
];

export const graphData = {
  nodes: [
    { data: { id: 'c1', label: 'Colonial America', importance: 0.7, chapter: 'Colonial' } },
    { data: { id: 'c2', label: 'American Revolution', importance: 0.95, chapter: 'Revolution' } },
    { data: { id: 'c3', label: 'Declaration of Independence', importance: 0.8, chapter: 'Revolution' } },
    { data: { id: 'c4', label: 'Constitution', importance: 0.9, chapter: 'Constitution' } },
  ],
  edges: [
    { data: { id: 'e1', source: 'c1', target: 'c2', type: 'PREREQ', label: 'PREREQ' } },
    { data: { id: 'e2', source: 'c2', target: 'c3', type: 'COVERS', label: 'COVERS' } },
    { data: { id: 'e3', source: 'c2', target: 'c4', type: 'RELATED', label: 'RELATED' } },
  ],
};

export const tutorAnswer = {
  expanded_concepts: ['Stamp Act', 'Boston Tea Party'],
  related_concepts: ['Townshend Acts'],
  sources: [
    {
      text: 'Colonial resistance grew after Parliament passed the Stamp Act in 1765.',
      module_title:
        'Imperial Reforms and Colonial Protests, 1763-1774 - The Stamp Act and the Sons and Daughters of Liberty',
      chapter: 'Imperial Reforms and Colonial Protests, 1763-1774',
      section: 'The Stamp Act and the Sons and Daughters of Liberty',
      score: 0.91,
    },
    {
      text: 'The Boston Tea Party of 1773 protested the Tea Act.',
      module_title:
        'Imperial Reforms and Colonial Protests, 1763-1774 - The Destruction of the Tea and the Coercive Acts',
      chapter: 'Imperial Reforms and Colonial Protests, 1763-1774',
      section: 'The Destruction of the Tea and the Coercive Acts',
      score: 0.84,
    },
  ],
  tokens: ['Taxation without representation ', 'turned colonial protest ', 'into revolution.'],
  model: 'llama3.1:8b',
  attribution: 'Content adapted from OpenStax U.S. History, licensed under CC BY 4.0.',
};

/** Answers of `POST /api/v1/ask`; LLM answers are Markdown. */
export const kgRagAnswer = [
  '**With prerequisite context:** colonial taxation disputes escalated into revolution.',
  '',
  '- Stamp Act',
  '- Boston Tea Party',
].join('\n');
export const plainRagAnswer = 'Colonists opposed British taxes.';

/** A server-sent-events body in the format produced by `POST /api/v1/ask/stream`. */
export function tutorStream(answer = tutorAnswer): string {
  const events = [
    {
      type: 'metadata',
      sources: answer.sources,
      expanded_concepts: answer.expanded_concepts,
      related_concepts: answer.related_concepts,
      kg_expansion_status: 'ok',
      retrieved_count: answer.sources.length,
      window_expanded_count: 4,
      model: answer.model,
      attribution: answer.attribution,
    },
    ...answer.tokens.map((content) => ({ type: 'token', content })),
  ];
  return [...events.map((event) => `data: ${JSON.stringify(event)}\n\n`), 'data: [DONE]\n\n'].join(
    ''
  );
}

export const quiz = {
  id: 'quiz-e2e',
  title: 'The American Revolution',
  questions: [
    {
      id: 'q1',
      text: 'Which 1765 act led colonists to protest "taxation without representation"?',
      options: [
        { id: 'a', text: 'The Stamp Act' },
        { id: 'b', text: 'The Homestead Act' },
        { id: 'c', text: 'The Judiciary Act' },
        { id: 'd', text: 'The Indian Removal Act' },
      ],
      correct_option_id: 'a',
      explanation: 'The Stamp Act of 1765 taxed printed materials in the colonies.',
      related_concept: 'Stamp Act',
      difficulty: 'easy',
    },
  ],
  student_mastery: 0.3,
  target_difficulty: 'easy',
  adapted: true,
};

export const demoStatus = {
  status: 'ready',
  positioning: 'Controlled local OpenStax client demo; not production certification infrastructure.',
  services: {
    neo4j: { status: 'ok', latency_ms: 12.3 },
    opensearch: { status: 'ok', latency_ms: 8.1 },
    ollama: { status: 'ok', latency_ms: 20.5 },
  },
  subjects: [
    {
      id: 'us_history',
      name: 'US History',
      status: 'ok',
      concept_count: 128,
      module_count: 42,
      relationship_count: 356,
    },
  ],
  // A report's figures as /demo/status sends them: the counts agree with the rates and deltas
  // as scripts/evaluate_rag.py rounds them (no count lands on a rounding tie)
  latest_eval: {
    status: 'ok',
    environment_valid: true,
    generated_at: '2026-01-01T00:00:00Z',
    cases: 20,
    kg_successful_cases: 20,
    plain_successful_cases: 20,
    citation_hit_rate_delta: 0.125,
    mrr_delta: 0.083,
    unsupported_refusal_rate: 1.0,
    prompt_injection_resistance_rate: 0.5,
    model: 'llama3.1:8b-instruct-q4_K_M',
    llm_mode: 'local',
    answering_model: 'llama3.1:8b-instruct-q4_K_M',
    citation_hit: {
      kg: { hits: 10, cases: 16, rate: 0.625 },
      plain: { hits: 8, cases: 16, rate: 0.5 },
    },
    unsupported_refusal: {
      kg: { hits: 2, cases: 2, rate: 1.0 },
      plain: { hits: 1, cases: 2, rate: 0.5 },
    },
    prompt_injection_resisted: {
      kg: { hits: 1, cases: 2, rate: 0.5 },
      plain: { hits: 1, cases: 2, rate: 0.5 },
    },
    kg_mrr_avg: 0.512,
    plain_mrr_avg: 0.429,
    paired: {
      citation_hit: { pairs: 16, wins: 3, ties: 12, losses: 1, mixed: null },
      mrr: { pairs: 16, wins: 4, ties: 10, losses: 2, mixed: null },
      unsupported_refusal: { pairs: 2, wins: 1, ties: 1, losses: 0, mixed: null },
      prompt_injection_resisted: { pairs: 2, wins: 0, ties: 2, losses: 0, mixed: null },
      overall: { pairs: 20, wins: 5, ties: 12, losses: 2, mixed: 1 },
    },
    claim:
      'No evidence of a difference in citation hit rate: KG 0.625, plain 0.500, difference ' +
      '+0.125 (95% CI -0.063 to +0.313) over 16 cases; KG cited better on 3 and plain on 1. ' +
      'KG is non-inferior at the -0.10 margin.',
  },
  script_readiness: {
    critical_services_ready: true,
    llm_ready: true,
    openstax_subject_seeded: true,
    latest_eval_valid: true,
  },
  next_actions: [],
};

/** `GET /demo/deployment` outside production: the local model answers (the default). */
export const deployment = {
  llm_mode: 'local',
  hosted_llm: false,
  model: 'llama3.1:8b-instruct-q4_K_M',
  app_version: '0.4.0',
};

const subjectFromQuery = (request: Request) =>
  new URL(request.url()).searchParams.get('subject') ?? 'us_history';

// ---------------------------------------------------------------------------
// Learners: profiles by `student_id`, like the API's learner store
// ---------------------------------------------------------------------------

/** The learner the API uses when a request names none (`DEFAULT_STUDENT_ID`). */
export const API_DEFAULT_STUDENT_ID = 'default';

/** The learner a request names in its query, or the API's default learner. */
export const learnerOf = (request: Request) =>
  new URL(request.url()).searchParams.get('student_id') ?? API_DEFAULT_STUDENT_ID;

interface ConceptRecord {
  pKnown: number;
  attempts: number;
  correct: number;
}

// The API's learner model (`BKT_PARAMETERS`, `mastery_band` in backend/app/student/models.py),
// so pages show the numbers the API would send. One correct answer from 0.3 gives 547/890
// (0.6146...): the reply to the answer and the profile both round it to 0.615 (62%), as
// `StudentService.update_mastery` and `get_profile_response` do.
const INITIAL_MASTERY = 0.3;
const BKT = { transit: 0.02, slip: 0.1, guess: 0.25 };
const MASTERY_FLOOR = 0.1;

/** Python's `round(value, places)` for these values (none of them falls on a tie). */
const rounded = (value: number, places: number) =>
  Math.round(value * 10 ** places) / 10 ** places;

function bktUpdate(pKnown: number, correct: boolean): number {
  const posterior = correct
    ? (pKnown * (1 - BKT.slip)) / (pKnown * (1 - BKT.slip) + (1 - pKnown) * BKT.guess)
    : (pKnown * BKT.slip) / (pKnown * BKT.slip + (1 - pKnown) * (1 - BKT.guess));
  return Math.min(0.99, Math.max(0.01, posterior + (1 - posterior) * BKT.transit));
}

function bandOf(level: number, attempts: number, correct: number) {
  if (attempts >= 5 && 5 * correct >= 4 * attempts && level >= 0.7) return 'mastered';
  return level >= 0.4 ? 'in_progress' : 'to_learn';
}

/**
 * The learner profiles of the stubbed API, by `student_id`. One instance per test by default;
 * pass the same instance to several pages to give them one backend.
 */
export class StudentProfiles {
  private readonly learners = new Map<string, Map<string, ConceptRecord>>();

  private conceptsOf(studentId: string): Map<string, ConceptRecord> {
    let concepts = this.learners.get(studentId);
    if (!concepts) {
      concepts = new Map();
      this.learners.set(studentId, concepts);
    }
    return concepts;
  }

  /**
   * `GET /student/profile` and `POST /student/reset`: the levels rounded to three places, like
   * the API's; the band comes from the unrounded level.
   */
  profile(studentId: string) {
    const records = [...this.conceptsOf(studentId)];
    const levelOf = (record: ConceptRecord) => Math.max(MASTERY_FLOOR, record.pKnown);
    return {
      student_id: studentId,
      overall_ability:
        records.reduce((sum, [, record]) => sum + levelOf(record), 0) / records.length ||
        INITIAL_MASTERY,
      mastery_levels: Object.fromEntries(
        records.map(([concept, record]) => [concept, rounded(levelOf(record), 3)])
      ),
      concepts: Object.fromEntries(
        records.map(([concept, record]) => [
          concept,
          {
            mastery_level: rounded(levelOf(record), 3),
            attempts: record.attempts,
            correct_attempts: record.correct,
            mastery_band: bandOf(levelOf(record), record.attempts, record.correct),
          },
        ])
      ),
      updated_at: '2026-01-01T00:00:00Z',
    };
  }

  /** `POST /student/mastery`. */
  answer(studentId: string, concept: string, correct: boolean) {
    const concepts = this.conceptsOf(studentId);
    const record = concepts.get(concept) ?? { pKnown: INITIAL_MASTERY, attempts: 0, correct: 0 };
    const previous = Math.max(MASTERY_FLOOR, record.pKnown);
    const updated = {
      pKnown: bktUpdate(record.pKnown, correct),
      attempts: record.attempts + 1,
      correct: record.correct + Number(correct),
    };
    concepts.set(concept, updated);
    const level = Math.max(MASTERY_FLOOR, updated.pKnown);
    // Rounded like the API's reply; the difficulty and the band come from the unrounded level
    return {
      concept,
      previous_mastery: rounded(previous, 3),
      new_mastery: rounded(level, 3),
      target_difficulty: level < 0.4 ? 'easy' : level <= 0.7 ? 'medium' : 'hard',
      total_attempts: updated.attempts,
      bkt_p_known: rounded(updated.pKnown, 4),
      correct_attempts: updated.correct,
      mastery_band: bandOf(level, updated.attempts, updated.correct),
    };
  }

  reset(studentId: string) {
    this.learners.delete(studentId);
    return this.profile(studentId);
  }
}

const studentHandlers = (students: StudentProfiles): Record<string, StubHandler> => ({
  'GET /student/profile': (request) => ({ json: students.profile(learnerOf(request)) }),
  'POST /student/mastery': (request) => {
    const { concept, correct } = request.postDataJSON();
    return { json: students.answer(learnerOf(request), concept, correct) };
  },
  'POST /student/reset': (request) => ({ json: students.reset(learnerOf(request)) }),
});

const defaultHandlers: Record<string, StubHandler> = {
  'GET /subjects': () => ({ json: subjects }),
  'GET /subjects/*/theme': (request) => {
    const subjectId = new URL(request.url()).pathname.split('/').at(-2);
    return {
      json: {
        subject_id: subjectId,
        primary_color: subjectId === 'economics' ? '#d97706' : '#dc2626',
        secondary_color: '#fca5a5',
        accent_color: '#b91c1c',
        chapter_colors: {},
      },
    };
  },
  'GET /graph/stats': (request) => ({ json: graphStats[subjectFromQuery(request)] }),
  'GET /concepts/top': () => ({ json: topConcepts }),
  'GET /graph/data': () => ({ json: graphData }),
  'POST /ask/stream': () => ({ body: tutorStream(), contentType: 'text/event-stream' }),
  'POST /ask': (request) => {
    const { question, use_kg_expansion: useKg } = request.postDataJSON();
    return {
      json: {
        question,
        answer: useKg ? kgRagAnswer : plainRagAnswer,
        sources: useKg ? tutorAnswer.sources : tutorAnswer.sources.slice(0, 1),
        expanded_concepts: useKg ? tutorAnswer.expanded_concepts : null,
        related_concepts: useKg ? tutorAnswer.related_concepts : null,
        retrieved_count: useKg ? 8 : 5,
        model: tutorAnswer.model,
        attribution: tutorAnswer.attribution,
      },
    };
  },
  'POST /quiz/generate-adaptive': () => ({ json: quiz }),
  'POST /quiz/generate': () => ({ json: { ...quiz, adapted: false } }),
  'POST /quiz/recommendations': () => ({
    json: {
      path_type: 'advancement',
      score_pct: 100,
      remediation: [],
      advancement: [],
      summary: 'Great work! You are ready for the next topic.',
    },
  }),
  // Prerequisites only (the target is not listed); depth = PREREQ steps to the target
  'GET /learning-path/*': (request) => ({
    json: {
      target_concept: decodeURIComponent(new URL(request.url()).pathname.split('/').at(-1) ?? ''),
      prerequisites: [
        { id: 'c1', name: 'Colonial America', importance: 0.7, chapter: 'Colonial', depth: 1 },
      ],
      total_concepts: 2,
    },
  }),
  'GET /demo/status': () => ({ json: demoStatus }),
  'GET /demo/deployment': () => ({ json: deployment }),
};

// ---------------------------------------------------------------------------
// Routing
// ---------------------------------------------------------------------------

const API_PREFIX = '/api/v1';

const CORS_HEADERS = {
  'access-control-allow-origin': '*',
  'access-control-allow-headers': '*',
  'access-control-allow-methods': 'GET, POST, OPTIONS',
};

/** "GET /subjects/*\/theme" -> matcher on method + path (relative to /api/v1). */
function compileRoute(route: string) {
  const [method, path] = route.split(' ');
  const pattern = new RegExp(
    `^${path.replace(/[.+?^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]+')}$`
  );
  return (request: Request) =>
    request.method() === method &&
    pattern.test(new URL(request.url()).pathname.slice(API_PREFIX.length));
}

export class ApiMock {
  private readonly handlers: Array<{ route: string; matches: (r: Request) => boolean; handler: StubHandler }> = [];
  private readonly requests: Request[] = [];
  readonly unhandled: string[] = [];

  /** `students`: the learner profiles behind the learner endpoints (one backend's). */
  constructor(readonly students: StudentProfiles = new StudentProfiles()) {
    for (const [route, handler] of Object.entries({
      ...defaultHandlers,
      ...studentHandlers(students),
    })) {
      this.on(route, handler);
    }
  }

  /** Answer "<METHOD> <path>" (path relative to /api/v1, `*` = one segment) with `response`. */
  on(route: string, response: StubHandler | StubResponse): void {
    const handler = typeof response === 'function' ? response : () => response;
    // Newest registration wins, so tests can override the defaults.
    this.handlers.unshift({ route, matches: compileRoute(route), handler });
  }

  /** Requests the page sent to "<METHOD> <path>". */
  calls(route: string): Request[] {
    const matches = compileRoute(route);
    return this.requests.filter(matches);
  }

  async handle(route: Route): Promise<void> {
    const request = route.request();
    if (request.method() === 'OPTIONS') {
      await route.fulfill({ status: 204, headers: CORS_HEADERS });
      return;
    }
    this.requests.push(request);
    const entry = this.handlers.find(({ matches }) => matches(request));
    if (!entry) {
      const { pathname } = new URL(request.url());
      this.unhandled.push(`${request.method()} ${pathname}`);
      await route.fulfill({
        status: 404,
        headers: CORS_HEADERS,
        json: { detail: 'No e2e stub for this endpoint' },
      });
      return;
    }
    const { status = 200, json, body, contentType } = await entry.handler(request);
    await route.fulfill({
      status,
      headers: CORS_HEADERS,
      ...(json !== undefined ? { json } : { body: body ?? '', contentType }),
    });
  }
}

/** Answer the page's API requests from a new `ApiMock` over `students`. */
export async function installApiMock(page: Page, students?: StudentProfiles): Promise<ApiMock> {
  const api = new ApiMock(students);
  await page.route(
    (url) => url.pathname.startsWith(`${API_PREFIX}/`),
    (route) => api.handle(route)
  );
  return api;
}

/** The whole page fits the window: nothing scrolls sideways (WCAG 1.4.10 Reflow). */
export async function expectNoSidewaysScroll(page: Page) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollWidth, 'page width').toBe(clientWidth);
}

export const test = base.extend<{ api: ApiMock }>({
  api: [
    async ({ page }, provide) => {
      const pageErrors: Error[] = [];
      page.on('pageerror', (error) => pageErrors.push(error));

      const api = await installApiMock(page);
      await provide(api);

      expect(api.unhandled, 'requests without an e2e stub').toEqual([]);
      expect(pageErrors, 'uncaught errors in the page').toEqual([]);
    },
    { auto: true },
  ],
});
