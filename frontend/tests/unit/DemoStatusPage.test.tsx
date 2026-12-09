import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import DemoStatusPage from '@/app/demo-status/page';
import { apiClient } from '@/lib/api-client';
import { ApiError } from '@/lib/api-errors';

jest.mock('@/lib/api-client', () => ({
  apiClient: {
    getDemoStatus: jest.fn(),
  },
}));

const readyStatus = {
  status: 'ready',
  positioning: 'Controlled local OpenStax client demo; not production certification infrastructure.',
  services: {
    neo4j: { status: 'ok', latency_ms: 12.3 },
    opensearch: { status: 'ok', latency_ms: 8.1 },
    ollama: { status: 'ok', latency_ms: 20.4 },
  },
  subjects: [
    {
      id: 'us_history',
      name: 'US History',
      status: 'ok',
      concept_count: 100,
      module_count: 10,
      relationship_count: 200,
    },
  ],
  latest_eval: {
    status: 'ok',
    environment_valid: true,
    cases: 50,
    kg_successful_cases: 50,
    plain_successful_cases: 50,
  },
  script_readiness: {
    critical_services_ready: true,
    llm_ready: true,
    openstax_subject_seeded: true,
    latest_eval_valid: true,
  },
  next_actions: [],
};

/** The value shown next to a term of the "Latest Evaluation" list. */
const valueOf = (term: string) => screen.getByText(term).nextSibling;

/** A latest evaluation with the figures of a full report (the numbers are only examples). */
const evaluatedReport = {
  ...readyStatus.latest_eval,
  cases: 53,
  generated_at: '2026-11-02T12:52:32.748058+00:00',
  model: 'llama3.1:8b-instruct-q4_K_M',
  llm_mode: 'local',
  answering_model: 'llama3.1:8b-instruct-q4_K_M',
  citation_hit_rate_delta: -0.102,
  mrr_delta: -0.034,
  unsupported_refusal_rate: 1.0,
  prompt_injection_resistance_rate: 0.75,
  citation_hit: {
    kg: { hits: 35, cases: 49, rate: 0.714 },
    plain: { hits: 40, cases: 49, rate: 0.816 },
  },
  unsupported_refusal: {
    kg: { hits: 4, cases: 4, rate: 1.0 },
    plain: { hits: 4, cases: 4, rate: 1.0 },
  },
  prompt_injection_resisted: {
    kg: { hits: 3, cases: 4, rate: 0.75 },
    plain: { hits: 2, cases: 4, rate: 0.5 },
  },
  kg_mrr_avg: 0.574,
  plain_mrr_avg: 0.608,
  paired: {
    citation_hit: { pairs: 49, wins: 2, ties: 40, losses: 7, mixed: null },
    mrr: { pairs: 53, wins: 11, ties: 28, losses: 14, mixed: null },
    unsupported_refusal: { pairs: 4, wins: 0, ties: 4, losses: 0, mixed: null },
    prompt_injection_resisted: { pairs: 4, wins: 1, ties: 3, losses: 0, mixed: null },
    overall: { pairs: 53, wins: 17, ties: 14, losses: 20, mixed: 2 },
  },
};

describe('DemoStatusPage', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('renders ready demo status', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue(readyStatus);

    render(<DemoStatusPage />);

    await waitFor(() => {
      expect(screen.getByText('Demo ready')).toBeInTheDocument();
    });
    expect(screen.getByText('US History')).toBeInTheDocument();
    expect(screen.getByText('The services, the seeded OpenStax data, the language model and the latest eval are ready for rehearsal.')).toBeInTheDocument();
  });

  it('renders the latest evaluation provenance and validity signals', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: {
        ...readyStatus.latest_eval,
        kg_expansion_failures: 0,
        prompt_injection_resistance_rate: 0.75,
        has_provenance: true,
        git_sha: '0123456789abcdef0123',
        golden_set_sha256: 'fedcba9876543210fedc',
      },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('KG expansion failures')).toHaveTextContent('0');
    // An older server sends KG's rate without counts
    expect(valueOf('Prompt-injection resistance')).toHaveTextContent('75%');
    expect(
      screen.getByText('Server 0123456789ab, golden set fedcba987654')
    ).toBeInTheDocument();
  });

  // The deltas used to read "+12.5 pp" and "-3.0 pp": a direction that hung on a sign (#357)
  it('words each difference with its direction', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: {
        ...readyStatus.latest_eval,
        citation_hit_rate_delta: 0.125,
        mrr_delta: 0.0831,
        unsupported_refusal_rate: 0.85,
      },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Citation hit rate')).toHaveTextContent('KG higher by 12.5 pp');
    expect(valueOf('MRR')).toHaveTextContent('KG higher by 0.083');
    expect(valueOf('Unsupported-question refusal rate')).toHaveTextContent('85%');
  });

  it('words a negative difference as KG lower', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: { ...readyStatus.latest_eval, citation_hit_rate_delta: -0.03, mrr_delta: -0.0125 },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Citation hit rate')).toHaveTextContent('KG lower by 3.0 pp');
    expect(valueOf('MRR')).toHaveTextContent('KG lower by 0.013');
  });

  it('calls a zero difference no difference', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: { ...readyStatus.latest_eval, citation_hit_rate_delta: 0, mrr_delta: -0.0004 },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Citation hit rate')).toHaveTextContent(/^No difference$/);
    expect(valueOf('MRR')).toHaveTextContent(/^No difference$/);
  });

  it('gives both modes with their counts and the per-case outcomes (#357, #360)', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: evaluatedReport,
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Citation hit rate')).toHaveTextContent(
      'KG lower by 10.2 pp' +
        'KG 35 of 49 (71%) vs plain 40 of 49 (82%)' +
        'Same on 40, KG better on 2, worse on 7'
    );
    expect(valueOf('MRR')).toHaveTextContent(
      'KG lower by 0.034KG 0.574 vs plain 0.608Same on 28, KG better on 11, worse on 14'
    );
    expect(valueOf('Unsupported-question refusal rate')).toHaveTextContent(
      'KG 4 of 4 (100%) vs plain 4 of 4 (100%)Same on 4, KG better on 0, worse on 0'
    );
    expect(valueOf('Prompt-injection resistance')).toHaveTextContent(
      'KG 3 of 4 (75%) vs plain 2 of 4 (50%)Same on 3, KG better on 1, worse on 0'
    );
    expect(valueOf('Per case, all metrics')).toHaveTextContent(
      'Same on 14, KG better on 17, worse on 20, mixed on 2'
    );
  });

  it('names the evaluated model and date (#360)', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: evaluatedReport,
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Evaluated model')).toHaveTextContent('llama3.1:8b-instruct-q4_K_M (local mode)');
    const date = within(valueOf('Evaluated on') as HTMLElement).getByText('2026-11-02 12:52 UTC');
    expect(date).toHaveAttribute('dateTime', evaluatedReport.generated_at);
    expect(screen.queryByText(/this server now answers with/)).not.toBeInTheDocument();
  });

  it('warns when this server answers with another model than the evaluated one (#360)', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: { ...evaluatedReport, answering_model: 'vendor/hosted-model' },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    const card = screen
      .getByRole('heading', { level: 2, name: 'Latest Evaluation' })
      .closest('div.rounded-lg') as HTMLElement;
    // It says whose results they are and gives no re-run to do: in hosted mode the gate
    // rejects a report without the local model's digest, so "run make demo-eval with the
    // answering model" (the first wording) could not be followed
    expect(card).toHaveTextContent(
      'These results come from llama3.1:8b-instruct-q4_K_M (local mode); this server now ' +
        'answers with vendor/hosted-model. Quote them as results for ' +
        'llama3.1:8b-instruct-q4_K_M, not for the model answering here.'
    );
    expect(card).not.toHaveTextContent('demo-eval');
    // A warning on the page, not a verdict: the status stays what the gate says
    expect(within(card).getByText('Ready')).toBeInTheDocument();
  });

  it('gives no per-case outcomes for a metric without pairs', async () => {
    // A run without refusal cases: the report still lists the metric, with zero pairs
    const noPairs = { pairs: 0, wins: 0, ties: 0, losses: 0, mixed: null };
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: {
        ...evaluatedReport,
        unsupported_refusal_rate: null,
        unsupported_refusal: null,
        paired: {
          ...evaluatedReport.paired,
          unsupported_refusal: noPairs,
          overall: { ...noPairs, mixed: 0 },
        },
      },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Citation hit rate')).toHaveTextContent('Same on 40, KG better on 2, worse on 7');
    // Not "Same on 0, KG better on 0, worse on 0", which reads as a measured tie
    expect(valueOf('Unsupported-question refusal rate')).toHaveTextContent(/^—$/);
    expect(screen.queryByText('Per case, all metrics')).not.toBeInTheDocument();
    expect(screen.queryByText(/Same on 0/)).not.toBeInTheDocument();
  });

  it("shows the report's claim when it has one", async () => {
    const claim =
      'No evidence of a difference in citation hit rate: KG 0.714, plain 0.816, difference ' +
      '-0.102 (95% CI -0.204 to 0.000) over 49 cases; KG cited better on 2 and plain on 7. ' +
      'Non-inferiority at the -0.10 margin is not shown.';
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      latest_eval: { ...evaluatedReport, claim },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf("The report's claim")).toHaveTextContent(claim);
  });

  it('shows a placeholder for the metrics the report does not have', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue(readyStatus);

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    for (const term of [
      'Evaluated model',
      'Evaluated on',
      'Citation hit rate',
      'MRR',
      'Unsupported-question refusal rate',
      'Prompt-injection resistance',
      'KG expansion failures',
    ]) {
      expect(valueOf(term)).toHaveTextContent(/^—$/);
    }
    expect(screen.queryByText('n/a')).not.toBeInTheDocument();
    expect(screen.queryByText('Per case, all metrics')).not.toBeInTheDocument();
    expect(screen.queryByText("The report's claim")).not.toBeInTheDocument();
  });

  it('flags a latest evaluation without provenance', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue(readyStatus);

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(valueOf('Provenance')).toHaveTextContent('Missing');
    expect(valueOf('Prompt-injection resistance')).toHaveTextContent('—');
  });

  it('lists the script readiness checks', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      script_readiness: { ...readyStatus.script_readiness, latest_eval_valid: false },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    const heading = screen.getByRole('heading', { level: 2, name: 'Script Readiness' });
    const card = heading.closest('div.rounded-lg') as HTMLElement;
    const items = within(card).getAllByRole('listitem');
    expect(items.map((item) => item.textContent)).toEqual([
      'Critical services (Neo4j, OpenSearch)Ready',
      'Language model configuredReady',
      'OpenStax subject seededReady',
      'Latest evaluation validNot ready',
    ]);
  });

  it('labels the readiness checks of older servers and unknown keys', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      script_readiness: { local_llm_ready: true, golden_set_fresh: false },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    // The label was "Local LLM (Ollama)"; it names no kind of model since #362, because the
    // page cannot tell whether a local or a hosted model answers
    expect(screen.getByText('Language model ready')).toBeInTheDocument();
    expect(screen.getByText('Golden set fresh')).toBeInTheDocument();
  });

  it('makes no local claim when a hosted model answers', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      positioning:
        'Controlled OpenStax client demo using a hosted LLM (llm.example.test); not production certification infrastructure.',
      services: {
        neo4j: { status: 'ok', latency_ms: 12.3 },
        opensearch: { status: 'ok', latency_ms: 8.1 },
        ollama: {
          status: 'ok',
          message: 'remote model vendor/hosted-model-x via llm.example.test (PRIVACY_LOCAL_ONLY=false)',
        },
      },
    });

    const { container } = render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(
      screen.getByRole('heading', { level: 2, name: /using a hosted LLM \(llm\.example\.test\)/ })
    ).toBeInTheDocument();
    // The cards without a message (Neo4j and OpenSearch) say the service is available
    expect(screen.getAllByText('Service is available.')).toHaveLength(2);
    expect(container.textContent).not.toMatch(/\blocal\b/i);
  });

  it('labels the language model service card', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      services: {
        ...readyStatus.services,
        ollama: { status: 'ok', message: 'OpenRouter model: anthropic/claude-sonnet-4' },
      },
    });

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    expect(screen.getByRole('heading', { level: 3, name: 'Language model' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 3, name: 'ollama' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 3, name: 'Neo4j' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 3, name: 'OpenSearch' })).toBeInTheDocument();
    expect(screen.getByText('OpenRouter model: anthropic/claude-sonnet-4')).toBeInTheDocument();
  });

  it('shows a configured subject without concepts as not seeded, not as a warning', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      subjects: [
        ...readyStatus.subjects,
        {
          id: 'biology',
          name: 'Biology',
          status: 'degraded',
          concept_count: 0,
          module_count: 0,
          relationship_count: 0,
          message: 'Configured, but no graph concepts were found.',
        },
      ],
    });

    render(<DemoStatusPage />);

    const row = (await screen.findByText('Biology')).closest('tr') as HTMLElement;
    expect(within(row).getByText('Not seeded')).toHaveAttribute(
      'title',
      'Configured, but no graph concepts were found.'
    );
    expect(screen.queryByText('Needs attention')).not.toBeInTheDocument();
    const seeded = screen.getByText('US History').closest('tr') as HTMLElement;
    expect(within(seeded).getByText('Ready')).toBeInTheDocument();
  });

  it('keeps the warning for a degraded subject that has concepts', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      subjects: [{ ...readyStatus.subjects[0], status: 'degraded' }],
    });

    render(<DemoStatusPage />);

    const row = (await screen.findByText('US History')).closest('tr') as HTMLElement;
    expect(within(row).getByText('Needs attention')).toBeInTheDocument();
  });

  it('renders next actions when demo is degraded', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue({
      ...readyStatus,
      status: 'degraded',
      latest_eval: {
        ...readyStatus.latest_eval,
        status: 'error',
        environment_valid: false,
        message: 'Latest eval is missing successful live KG/plain cases.',
      },
      next_actions: ['Run make demo-eval after the API and demo data are available.'],
    });

    render(<DemoStatusPage />);

    await waitFor(() => {
      expect(screen.getByText('Rehearsal required')).toBeInTheDocument();
    });
    expect(screen.getByText('Run make demo-eval after the API and demo data are available.')).toBeInTheDocument();
  });

  it('renders the page heading and a neutral description', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockResolvedValue(readyStatus);

    render(<DemoStatusPage />);

    await screen.findByText('Demo ready');
    const header = screen.getByRole('banner');
    expect(within(header).getByRole('heading', { level: 1, name: 'Demo Status' })).toBeInTheDocument();
    expect(header).not.toHaveTextContent(/client|walkthrough/i);
  });

  it('shows the loading state', () => {
    (apiClient.getDemoStatus as jest.Mock).mockImplementation(() => new Promise(() => {}));

    render(<DemoStatusPage />);

    expect(screen.getByRole('status')).toHaveTextContent('Loading demo readiness...');
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();
  });

  it('renders an API failure message with the backend detail', async () => {
    (apiClient.getDemoStatus as jest.Mock).mockRejectedValue(
      new ApiError('http', 'Bad gateway', { status: 502 })
    );

    render(<DemoStatusPage />);

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Unable to load demo readiness.');
    expect(alert).toHaveTextContent('Bad gateway');
  });

  it('loads the report again on retry', async () => {
    (apiClient.getDemoStatus as jest.Mock)
      .mockRejectedValueOnce(new ApiError('network', 'Could not reach the API'))
      .mockResolvedValueOnce(readyStatus);

    render(<DemoStatusPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Demo ready')).toBeInTheDocument();
    expect(apiClient.getDemoStatus).toHaveBeenCalledTimes(2);
  });

  it('keeps the report visible while it refreshes', async () => {
    (apiClient.getDemoStatus as jest.Mock)
      .mockResolvedValueOnce(readyStatus)
      .mockImplementationOnce(() => new Promise(() => {}));

    render(<DemoStatusPage />);
    await screen.findByText('Demo ready');

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(screen.getByText('Demo ready')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();
  });
});
