import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import ComparisonPage from '@/app/comparison/page';
import { apiClient } from '@/lib/api-client';
import { ApiError } from '@/lib/api-errors';
import { COMPARISON_EXAMPLES } from '@/lib/examples';
import { useAppStore } from '@/lib/store';
import type { QuestionResponse, Source } from '@/lib/types';

jest.mock('@/lib/api-client', () => ({
  apiClient: {
    askQuestion: jest.fn(),
  },
}));

// react-markdown is ESM-only; the real rendering is covered by the Playwright suite
jest.mock('react-markdown', () => function MockMarkdown({ children }: { children: string }) {
  return <div data-testid="markdown">{children}</div>;
});

const mockAskQuestion = apiClient.askQuestion as jest.Mock;
const initialStoreState = useAppStore.getState();

const source = (id: string, section: string, text = `${section}: the passage.`): Source => ({
  id,
  text,
  module_title: `Imperial Reforms - ${section}`,
  chapter: 'Imperial Reforms and Colonial Protests, 1763-1774',
  section,
  score: 0.03,
});

// The two retrievals share four of their five passages, in a different order
const stampAct = source('m50020_3', 'The Stamp Act');
const teaAct = source('m50022_1', 'The Tea Act');
const townshend = source('m50021_2', 'The Townshend Acts');
const coerciveActs = source('m50022_9', 'The Coercive Acts');
const sonsOfLiberty = source('m50020_7', 'Sons of Liberty');
const navigationActs = source('m50017_4', 'The Navigation Acts');

const kgAnswer: QuestionResponse = {
  question: 'What caused the American Revolution?',
  answer:
    '**Taxation** without representation [1]:\n\n- Stamp Act [1]\n- Tea Act [2]\n\nThe Sons of Liberty organised the protests [5].',
  sources: [stampAct, teaAct, townshend, coerciveActs, sonsOfLiberty],
  expanded_concepts: ['Stamp Act', 'Boston Tea Party'],
  related_concepts: Array.from({ length: 10 }, (_, index) => `Neighbour ${index + 1}`),
  kg_expansion_status: 'ok',
  retrieved_count: 5,
  model: 'llama3.1:8b',
  attribution: 'OpenStax',
};

const plainAnswer: QuestionResponse = {
  ...kgAnswer,
  answer: 'Colonists opposed British taxes [1] and trade rules [3].',
  sources: [stampAct, teaAct, navigationActs, townshend, coerciveActs],
  expanded_concepts: null,
  related_concepts: null,
  kg_expansion_status: 'disabled',
  retrieved_count: 5,
};

/** A promise and the function that resolves it. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => (resolve = done));
  return { promise, resolve };
}

/** The [n] markers of an answer, in order of first use. */
const citations = (answer: string) => [
  ...new Set([...answer.matchAll(/\[(\d+)\]/g)].map((match) => Number(match[1]))),
];

/** Answer by the use_kg_expansion flag of the request. */
function answerWith(kg: () => Promise<QuestionResponse>, plain: () => Promise<QuestionResponse>) {
  mockAskQuestion.mockImplementation((request: { use_kg_expansion: boolean }) =>
    request.use_kg_expansion ? kg() : plain()
  );
}

const questionInput = () => screen.getByLabelText('Ask a question to compare both approaches:');
const compareButton = () => screen.getByRole('button', { name: /Compare Approaches|Comparing/ });
// Matching titles for the two sides (#357): neither is presented as the better one
const kgPanel = () => screen.getByRole('region', { name: 'KG expansion on' });
const plainPanel = () => screen.getByRole('region', { name: 'KG expansion off' });
const explainer = () => screen.getByRole('region', { name: 'How KG Expansion Works' });
const sourceItems = (panel: HTMLElement) =>
  within(within(panel).getByRole('list', { name: 'Sources' })).getAllByRole('listitem');
const sourceButtons = (panel: HTMLElement) =>
  within(within(panel).getByRole('list', { name: 'Sources' })).getAllByRole('button');
const summary = () => screen.queryByRole('region', { name: 'Source overlap' });
/** The value of a stat (`<dt>` label, `<dd>` value) in a panel. */
const stat = (panel: HTMLElement, label: string) => within(panel).getByText(label).nextElementSibling;

function compare(question = 'What caused the American Revolution?') {
  fireEvent.change(questionInput(), { target: { value: question } });
  fireEvent.click(compareButton());
}

describe('ComparisonPage', () => {
  // The page times each answer with performance.now(); tests move this clock forward
  let clock = 0;

  beforeEach(() => {
    jest.clearAllMocks();
    useAppStore.setState(initialStoreState);
    answerWith(
      () => Promise.resolve(kgAnswer),
      () => Promise.resolve(plainAnswer)
    );
    clock = 0;
    jest.spyOn(performance, 'now').mockImplementation(() => clock);
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  describe('form', () => {
    it('renders the heading and the question field', () => {
      render(<ComparisonPage />);

      expect(
        screen.getByRole('heading', { level: 1, name: 'KG Expansion On and Off' })
      ).toBeInTheDocument();
      expect(questionInput()).toHaveAttribute(
        'placeholder',
        'e.g., Why did colonists protest with the Boston Tea Party?'
      );
    });

    it("shows the current subject's first example as the placeholder", () => {
      useAppStore.setState({ currentSubject: 'economics' });

      render(<ComparisonPage />);

      expect(questionInput()).toHaveAttribute(
        'placeholder',
        'e.g., How do supply and demand determine prices?'
      );
    });

    it('enables Compare only when a question is entered', () => {
      render(<ComparisonPage />);

      expect(compareButton()).toBeDisabled();
      fireEvent.change(questionInput(), { target: { value: '   ' } });
      expect(compareButton()).toBeDisabled();
      fireEvent.change(questionInput(), { target: { value: 'Why?' } });
      expect(compareButton()).toBeEnabled();
    });

    it('offers example questions for the current subject', () => {
      useAppStore.setState({ currentSubject: 'economics' });

      render(<ComparisonPage />);

      fireEvent.click(screen.getByRole('button', { name: 'Explain the causes of inflation' }));
      expect(questionInput()).toHaveValue('Explain the causes of inflation');
    });

    it('offers the US History examples that the tutor answers (#340)', () => {
      render(<ComparisonPage />);

      fireEvent.click(
        screen.getByRole('button', { name: 'Why did colonists protest with the Boston Tea Party?' })
      );
      expect(questionInput()).toHaveValue('Why did colonists protest with the Boston Tea Party?');
      for (const question of COMPARISON_EXAMPLES.us_history) {
        expect(screen.getByRole('button', { name: question })).toBeInTheDocument();
      }
      // Left out: its KG expansion is empty, so both answers would be the same
      expect(
        screen.queryByRole('button', {
          name: 'What was the Harlem Renaissance and why was it important?',
        })
      ).not.toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: 'What caused the American Revolution?' })
      ).not.toBeInTheDocument();
    });

    it.each(['chemistry', 'constructor'])(
      'falls back to the US History examples for the subject %s',
      (subject) => {
        useAppStore.setState({ currentSubject: subject });

        render(<ComparisonPage />);

        expect(
          screen.getByRole('button', { name: 'Why did colonists protest with the Boston Tea Party?' })
        ).toBeInTheDocument();
      }
    );
  });

  describe('comparing', () => {
    it('asks the question with and without KG expansion', async () => {
      useAppStore.setState({ currentSubject: 'economics' });
      render(<ComparisonPage />);

      compare('  How do prices form?  ');

      // Both answers are in (the explainer is always shown, so it no longer signals that)
      await waitFor(() => expect(screen.getAllByTestId('markdown')).toHaveLength(2));
      expect(mockAskQuestion).toHaveBeenCalledTimes(2);
      expect(mockAskQuestion).toHaveBeenCalledWith(
        { question: 'How do prices form?', use_kg_expansion: true, top_k: 5 },
        'economics',
        { signal: expect.any(AbortSignal) }
      );
      expect(mockAskQuestion).toHaveBeenCalledWith(
        { question: 'How do prices form?', use_kg_expansion: false, top_k: 5 },
        'economics',
        { signal: expect.any(AbortSignal) }
      );
    });

    it('renders both answers as Markdown with their details', async () => {
      render(<ComparisonPage />);

      compare();

      const kg = await screen.findByRole('region', { name: 'KG expansion on' });
      expect(within(kg).getByTestId('markdown')).toHaveTextContent('**Taxation** without representation');
      expect(within(kg).getByText('Concepts used (2):')).toBeInTheDocument();
      expect(within(kg).getByText('Boston Tea Party')).toBeInTheDocument();
      expect(
        within(kg).getByText(
          'Related in the graph, not searched: Neighbour 1, Neighbour 2, Neighbour 3, Neighbour 4, Neighbour 5, Neighbour 6, Neighbour 7, Neighbour 8 and 2 more'
        )
      ).toBeInTheDocument();

      const plain = plainPanel();
      expect(within(plain).getByTestId('markdown')).toHaveTextContent('Colonists opposed British taxes');
      expect(within(plain).queryByText(/Concepts used/)).not.toBeInTheDocument();
      expect(within(plain).queryByText(/Related in the graph/)).not.toBeInTheDocument();
    });

    it('shows shared sources, answer time and model instead of constant counts (#358)', async () => {
      const kgReply = deferred<QuestionResponse>();
      const plainReply = deferred<QuestionResponse>();
      answerWith(
        () => kgReply.promise,
        () => plainReply.promise
      );
      render(<ComparisonPage />);
      clock = 1000;
      compare();

      clock = 1850;
      await act(async () => kgReply.resolve(kgAnswer));
      // Until the other answer is in, there is nothing to compare with
      expect(within(kgPanel()).queryByText('Shared sources')).not.toBeInTheDocument();
      expect(stat(kgPanel(), 'Answer time')).toHaveTextContent('850 ms');

      clock = 6300;
      await act(async () => plainReply.resolve(plainAnswer));

      for (const [panel, time] of [
        [kgPanel(), '850 ms'],
        [plainPanel(), '5.3 s'],
      ] as const) {
        expect(stat(panel, 'Shared sources')).toHaveTextContent('4 of 5');
        expect(stat(panel, 'Answer time')).toHaveTextContent(time);
        expect(stat(panel, 'Model')).toHaveTextContent('llama3.1:8b');
        expect(within(panel).queryByText('Retrieved Chunks')).not.toBeInTheDocument();
        expect(within(panel).queryByText('Concepts Used')).not.toBeInTheDocument();
        expect(within(panel).queryByText(/sources? from the knowledge base/)).not.toBeInTheDocument();
      }
    });

    it('shows each answer as soon as it arrives', async () => {
      let answerPlain!: (response: QuestionResponse) => void;
      answerWith(
        () => Promise.resolve(kgAnswer),
        () => new Promise((resolve) => (answerPlain = resolve))
      );
      render(<ComparisonPage />);

      compare();

      await within(kgPanel()).findByTestId('markdown');
      expect(within(plainPanel()).getByRole('status')).toHaveTextContent('Generating answer');
      expect(compareButton()).toHaveTextContent('Comparing...');
      expect(compareButton()).toBeDisabled();
      expect(questionInput()).toBeDisabled();

      await act(async () => answerPlain(plainAnswer));

      expect(within(plainPanel()).getByTestId('markdown')).toBeInTheDocument();
      expect(compareButton()).toHaveTextContent('Compare Approaches');
    });

    it('shows a failed answer with its error while keeping the other one', async () => {
      answerWith(
        () => Promise.resolve(kgAnswer),
        () => Promise.reject(new ApiError('timeout', 'The server did not respond within 180 seconds.'))
      );
      render(<ComparisonPage />);

      compare();

      const alert = await within(plainPanel()).findByRole('alert');
      expect(alert).toHaveTextContent('Unable to get this answer.');
      expect(alert).toHaveTextContent('The server did not respond within 180 seconds.');
      expect(within(kgPanel()).getByTestId('markdown')).toBeInTheDocument();
      expect(explainer()).toBeInTheDocument();
    });

    it('retries only the failed answer', async () => {
      let plainAttempts = 0;
      answerWith(
        () => Promise.resolve(kgAnswer),
        () =>
          ++plainAttempts === 1
            ? Promise.reject(new ApiError('http', 'LLM service temporarily unavailable', { status: 503 }))
            : Promise.resolve(plainAnswer)
      );
      render(<ComparisonPage />);
      compare();

      fireEvent.click(await within(plainPanel()).findByRole('button', { name: 'Retry' }));

      expect(await within(plainPanel()).findByTestId('markdown')).toHaveTextContent(
        'Colonists opposed British taxes [1]'
      );
      expect(mockAskQuestion).toHaveBeenCalledTimes(3);
      expect(mockAskQuestion).toHaveBeenLastCalledWith(
        expect.objectContaining({ question: 'What caused the American Revolution?', use_kg_expansion: false }),
        'us_history',
        expect.anything()
      );
    });

    it('shows both errors when the backend fails', async () => {
      const failure = () => Promise.reject(new ApiError('http', 'An internal error occurred', { status: 500 }));
      answerWith(failure, failure);
      render(<ComparisonPage />);

      compare();

      await waitFor(() => expect(screen.getAllByRole('alert')).toHaveLength(2));
      for (const alert of screen.getAllByRole('alert')) {
        expect(alert).toHaveTextContent('An internal error occurred');
      }
      // The explainer is about the comparison, not an answer, so it stays (#357; it used to be
      // shown only once an answer had arrived)
      expect(explainer()).toBeInTheDocument();
    });

    it('describes unexpected errors generically', async () => {
      answerWith(
        () => Promise.resolve(kgAnswer),
        () => Promise.reject(new TypeError('x is undefined'))
      );
      render(<ComparisonPage />);

      compare();

      expect(await within(plainPanel()).findByRole('alert')).toHaveTextContent(
        'Something went wrong. Please try again.'
      );
    });
  });

  describe('neutral comparison (#357)', () => {
    it('says before the first question that the answers often share passages, linking Demo Status', () => {
      render(<ComparisonPage />);

      expect(mockAskQuestion).not.toHaveBeenCalled();
      expect(explainer()).toHaveTextContent(
        'The two answers often cite the same passages; Demo Status shows how often KG ' +
          'expansion helped, made no difference or hurt.'
      );
      expect(within(explainer()).getByRole('link', { name: 'Demo Status' })).toHaveAttribute(
        'href',
        '/demo-status'
      );
      // The measured effect is read from the latest report on Demo Status, never written here
      expect(explainer().textContent).not.toMatch(/\bmost\b|\d/i);
    });

    it('titles and styles both answers alike', async () => {
      render(<ComparisonPage />);

      compare();

      await within(plainPanel()).findByRole('list', { name: 'Sources' });
      const [kg, plain] = [kgPanel(), plainPanel()];
      const kgTitle = within(kg).getByRole('heading', { level: 3, name: 'KG expansion on' });
      const plainTitle = within(plain).getByRole('heading', { level: 3, name: 'KG expansion off' });
      expect(kg.className).toBe(plain.className);
      expect(kgTitle.className).toBe(plainTitle.className);
      expect(kgTitle.parentElement?.className).toBe(plainTitle.parentElement?.className);
      // No icon on one side only, and no colour that reads as the winning side
      expect(kgTitle.parentElement?.querySelectorAll('svg')).toHaveLength(0);
      expect(plainTitle.parentElement?.querySelectorAll('svg')).toHaveLength(0);
      expect(screen.getByRole('main').querySelectorAll('[class*="green"]')).toHaveLength(0);
      // A source only one answer used is marked the same way on either side
      expect(within(kg).getByText('Only with KG').className).toBe(
        within(plain).getByText('Only without KG').className
      );
    });

    it('lists the concepts used as a list', async () => {
      render(<ComparisonPage />);

      compare();

      const concepts = await within(kgPanel()).findByRole('list', { name: 'Concepts used' });
      expect(within(concepts).getAllByRole('listitem').map((item) => item.textContent)).toEqual(
        kgAnswer.expanded_concepts
      );
    });
  });

  describe('sources (#358)', () => {
    it("lists each answer's sources with shared and only-one-side marks", async () => {
      render(<ComparisonPage />);

      compare();

      await within(plainPanel()).findByRole('list', { name: 'Sources' });
      expect(sourceButtons(kgPanel()).map((button) => button.textContent)).toEqual([
        'Source 1: [1] The Stamp Act Shared',
        'Source 2: [2] The Tea Act Shared',
        'Source 3: [3] The Townshend Acts Shared',
        'Source 4: [4] The Coercive Acts Shared',
        'Source 5: [5] Sons of Liberty Only with KG',
      ]);
      expect(sourceButtons(plainPanel()).map((button) => button.textContent)).toEqual([
        'Source 1: [1] The Stamp Act Shared',
        'Source 2: [2] The Tea Act Shared',
        'Source 3: [3] The Navigation Acts Only without KG',
        'Source 4: [4] The Townshend Acts Shared',
        'Source 5: [5] The Coercive Acts Shared',
      ]);
      // The visible number is the answer's [n]; screen readers hear "Source n"
      expect(sourceButtons(kgPanel())[4]).toHaveAccessibleName(
        'Source 5: Sons of Liberty Only with KG'
      );
    });

    it('resolves each [n] in an answer to the n-th listed source on its side', async () => {
      render(<ComparisonPage />);

      compare();

      await within(plainPanel()).findByRole('list', { name: 'Sources' });
      for (const [panel, response] of [
        [kgPanel(), kgAnswer],
        [plainPanel(), plainAnswer],
      ] as const) {
        const items = sourceItems(panel);
        const cited = citations(response.answer);
        expect(cited.length).toBeGreaterThan(1);
        for (const n of cited) {
          expect(items[n - 1]).toHaveTextContent(`[${n}]`);
          expect(items[n - 1]).toHaveTextContent(response.sources[n - 1].section as string);
        }
      }
      // [3] cites a different passage on each side
      expect(sourceItems(kgPanel())[2]).toHaveTextContent('The Townshend Acts');
      expect(sourceItems(plainPanel())[2]).toHaveTextContent('The Navigation Acts');
    });

    it('summarises the overlap and both answer times above the answers', async () => {
      const kgReply = deferred<QuestionResponse>();
      const plainReply = deferred<QuestionResponse>();
      answerWith(
        () => kgReply.promise,
        () => plainReply.promise
      );
      render(<ComparisonPage />);
      clock = 1000;
      compare();

      clock = 6300;
      await act(async () => plainReply.resolve(plainAnswer));
      expect(summary()).not.toBeInTheDocument();
      expect(within(plainPanel()).queryByText('Only without KG')).not.toBeInTheDocument();

      clock = 7100;
      await act(async () => kgReply.resolve(kgAnswer));

      expect(summary()).toHaveTextContent(
        '4 of 5 passages shared · 1 only with KG · 1 only without KG · answers in 6.1 s with KG, 5.3 s without'
      );
      // Above the answers
      expect(
        summary()!.compareDocumentPosition(kgPanel()) & Node.DOCUMENT_POSITION_FOLLOWING
      ).toBeTruthy();
    });

    it('words the timing note so that it holds after a retry', async () => {
      let plainAttempts = 0;
      answerWith(
        () => Promise.resolve(kgAnswer),
        () =>
          ++plainAttempts === 1
            ? Promise.reject(new ApiError('http', 'LLM service temporarily unavailable', { status: 503 }))
            : Promise.resolve(plainAnswer)
      );
      render(<ComparisonPage />);
      compare();

      // A retry sends only the failed question, so the two did not run at the same time
      fireEvent.click(await within(plainPanel()).findByRole('button', { name: 'Retry' }));
      await within(plainPanel()).findByTestId('markdown');

      expect(summary()).toHaveTextContent(
        'Times run from sending the question to the full answer, measured in this browser. ' +
          'When both questions run at once, a model that answers one at a time makes the other wait.'
      );
    });

    it('leaves the sources unmarked while the other answer is missing', async () => {
      answerWith(
        () => Promise.resolve(kgAnswer),
        () => Promise.reject(new ApiError('http', 'LLM service temporarily unavailable', { status: 503 }))
      );
      render(<ComparisonPage />);

      compare();

      await within(plainPanel()).findByRole('alert');
      expect(sourceButtons(kgPanel()).map((button) => button.textContent)).toEqual([
        'Source 1: [1] The Stamp Act',
        'Source 2: [2] The Tea Act',
        'Source 3: [3] The Townshend Acts',
        'Source 4: [4] The Coercive Acts',
        'Source 5: [5] Sons of Liberty',
      ]);
      expect(summary()).not.toBeInTheDocument();
    });

    it('matches sources without a chunk id by section and text', async () => {
      const withoutId = ({ id: _id, ...rest }: Source): Source => rest;
      answerWith(
        () =>
          Promise.resolve({
            ...kgAnswer,
            sources: [withoutId(stampAct), withoutId(source('', 'The Tea Act', 'One passage.'))],
          }),
        () =>
          Promise.resolve({
            ...plainAnswer,
            sources: [withoutId(stampAct), withoutId(source('', 'The Tea Act', 'Another passage.'))],
          })
      );
      render(<ComparisonPage />);

      compare();

      await waitFor(() => expect(summary()).toBeInTheDocument());
      expect(summary()).toHaveTextContent('1 of 2 passages shared · 1 only with KG · 1 only without KG');
      expect(sourceButtons(kgPanel())[0]).toHaveTextContent('Shared');
      expect(sourceButtons(kgPanel())[1]).toHaveTextContent('Only with KG');
    });

    it('counts unequal source lists against each side', async () => {
      answerWith(
        () => Promise.resolve(kgAnswer),
        () => Promise.resolve({ ...plainAnswer, sources: [stampAct, navigationActs, teaAct] })
      );
      render(<ComparisonPage />);

      compare();

      await waitFor(() => expect(summary()).toBeInTheDocument());
      expect(summary()).toHaveTextContent(
        '2 passages shared (5 with KG, 3 without) · 3 only with KG · 1 only without KG'
      );
      expect(stat(kgPanel(), 'Shared sources')).toHaveTextContent('2 of 5');
      expect(stat(plainPanel(), 'Shared sources')).toHaveTextContent('2 of 3');
    });

    it('opens one source at a time to read it', async () => {
      const longText = `${'The colonists protested. '.repeat(12)}End of the passage.`;
      answerWith(
        () =>
          Promise.resolve({
            ...kgAnswer,
            sources: [stampAct, source('m50022_1', 'The Tea Act', longText)],
          }),
        () => Promise.resolve(plainAnswer)
      );
      render(<ComparisonPage />);
      compare();
      await within(plainPanel()).findByRole('list', { name: 'Sources' });
      const [first, second] = sourceButtons(kgPanel());

      fireEvent.click(first);

      expect(first).toHaveAttribute('aria-expanded', 'true');
      const panel = document.getElementById(first.getAttribute('aria-controls') as string);
      expect(panel).toHaveTextContent('Imperial Reforms and Colonial Protests, 1763-1774');
      expect(panel).toHaveTextContent('The Stamp Act: the passage.');

      fireEvent.click(second);

      expect(first).toHaveAttribute('aria-expanded', 'false');
      expect(second).toHaveAttribute('aria-expanded', 'true');
      expect(within(kgPanel()).queryByText('The Stamp Act: the passage.')).not.toBeInTheDocument();
      expect(within(kgPanel()).queryByText(/End of the passage\./)).not.toBeInTheDocument();
      fireEvent.click(within(kgPanel()).getByRole('button', { name: 'Show full text' }));
      expect(within(kgPanel()).getByText(/End of the passage\./)).toBeInTheDocument();

      fireEvent.click(second);

      expect(second).toHaveAttribute('aria-expanded', 'false');
      expect(within(kgPanel()).queryByText(/The colonists protested/)).not.toBeInTheDocument();
    });
  });

  describe('cancellation', () => {
    it('starts over and cancels running requests when the subject changes', async () => {
      mockAskQuestion.mockImplementation(() => new Promise(() => {}));
      render(<ComparisonPage />);
      compare();
      const signals: AbortSignal[] = mockAskQuestion.mock.calls.map((call) => call[2].signal);

      act(() => useAppStore.getState().setCurrentSubject('economics'));

      expect(signals.every((signal) => signal.aborted)).toBe(true);
      expect(questionInput()).toHaveValue('');
      expect(screen.queryByRole('region', { name: 'KG expansion on' })).not.toBeInTheDocument();
    });

    it('cancels running requests when the page is left', () => {
      mockAskQuestion.mockImplementation(() => new Promise(() => {}));
      const { unmount } = render(<ComparisonPage />);
      compare();
      const signals: AbortSignal[] = mockAskQuestion.mock.calls.map((call) => call[2].signal);

      unmount();

      expect(signals.every((signal) => signal.aborted)).toBe(true);
    });

    it('ignores an answer that arrives after it was cancelled', async () => {
      const replies: Array<(error: unknown) => void> = [];
      mockAskQuestion.mockImplementation(
        () => new Promise((_resolve, reject) => replies.push(reject))
      );
      render(<ComparisonPage />);
      compare();

      act(() => useAppStore.getState().setCurrentSubject('economics'));
      await act(async () => replies.forEach((reject) => reject(new ApiError('aborted', 'The request was cancelled.'))));

      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });
});
