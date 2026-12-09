import { StrictMode } from 'react';
import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ChatPage from '@/app/chat/page';
import { apiClient, type StreamCallbacks } from '@/lib/api-client';
import { ABORTED_MESSAGE, ApiError } from '@/lib/api-errors';
import { CHAT_EXAMPLES } from '@/lib/examples';
import { CHAT_STORAGE_KEY, CHAT_STORAGE_VERSION, useAppStore, useChatStore } from '@/lib/store';
import type { KGExpansionStatus, Source } from '@/lib/types';

// Mock the API client
jest.mock('@/lib/api-client', () => ({
  apiClient: {
    askQuestionStream: jest.fn(),
  },
}));

// Mock next/navigation
const mockPush = jest.fn();
const mockReplace = jest.fn();
let mockSearchParams = new URLSearchParams();
jest.mock('next/navigation', () => ({
  useRouter: () => ({
    push: mockPush,
    replace: mockReplace,
    prefetch: jest.fn(),
    back: jest.fn(),
  }),
  usePathname: () => '/chat',
  useSearchParams: () => mockSearchParams,
}));

// react-markdown is ESM-only; the real rendering is covered by the Playwright suite
jest.mock('react-markdown', () => function MockMarkdown({ children }: { children: string }) {
  return <div data-testid="markdown">{children}</div>;
});

const mockStream = apiClient.askQuestionStream as jest.Mock;

// Reset store between tests
const initialStoreState = useAppStore.getState();

interface StreamedAnswer {
  answer: string;
  sources?: Source[];
  expanded_concepts?: string[] | null;
  related_concepts?: string[] | null;
  /** Omitted (like an untagged build older than v0.3.0) unless given. */
  kg_expansion_status?: KGExpansionStatus;
  retrieved_count?: number;
  window_expanded_count?: number | null;
  model?: string;
  attribution?: string;
}

/** Stream the answer through the callbacks and finish (the promise resolves when done). */
function mockStreamResponse({
  answer,
  sources = [],
  expanded_concepts = [],
  related_concepts,
  kg_expansion_status,
  retrieved_count = 0,
  window_expanded_count,
  model = 'llama3.1:8b',
  attribution = 'OpenStax US History',
}: StreamedAnswer) {
  return mockStream.mockImplementation(
    async (_request: unknown, _subject: unknown, callbacks: StreamCallbacks) => {
      callbacks.onMetadata?.({
        type: 'metadata',
        sources,
        expanded_concepts,
        related_concepts,
        kg_expansion_status,
        retrieved_count,
        window_expanded_count,
        model,
        attribution,
      });
      callbacks.onToken?.(answer);
    }
  );
}

/** A stream that never finishes (until it is aborted). */
function mockStreamHanging() {
  return mockStream.mockImplementation(() => new Promise(() => {}));
}

/** A stream that fails with an API error. */
function mockStreamError(message: string) {
  return mockStream.mockRejectedValue(new ApiError('http', message, { status: 503 }));
}

/** A stream that sends `token`, then waits until it is aborted (as when the page is left). */
function mockStreamCutOff(token: string) {
  return mockStream.mockImplementation(
    (_request: unknown, _subject: unknown, callbacks: StreamCallbacks, signal: AbortSignal) => {
      callbacks.onToken?.(token);
      return new Promise((_resolve, reject) => {
        signal.addEventListener('abort', () => reject(new ApiError('aborted', ABORTED_MESSAGE)));
      });
    }
  );
}

/** Conversations saved in sessionStorage by an earlier load of the page in this tab. */
function saveConversations(conversations: Record<string, object[]>) {
  sessionStorage.setItem(
    CHAT_STORAGE_KEY,
    JSON.stringify({ state: { conversations }, version: CHAT_STORAGE_VERSION })
  );
}

const savedConversation = () =>
  JSON.parse(sessionStorage.getItem(CHAT_STORAGE_KEY) ?? 'null')?.state.conversations;

const stampActQuestion = { role: 'user', content: 'What was the Stamp Act?' };
const stampActAnswer = {
  role: 'assistant',
  content: 'A 1765 tax on printed paper in the colonies.',
  question: 'What was the Stamp Act?',
  response: {
    question: 'What was the Stamp Act?',
    answer: 'A 1765 tax on printed paper in the colonies.',
    sources: [{ text: 'Parliament passed the Stamp Act in 1765.', section: 'The Stamp Act', score: 0.9 }],
    expanded_concepts: ['Stamp Act'],
    related_concepts: ['Sugar Act'],
    kg_expansion_status: 'ok',
    retrieved_count: 1,
    window_expanded_count: null,
    model: 'llama3.1:8b',
    attribution: 'OpenStax US History',
  },
};
const gdpQuestion = { role: 'user', content: 'What is GDP?' };
const gdpAnswer = {
  role: 'assistant',
  content: 'The value of all final goods and services produced in a year.',
  question: 'What is GDP?',
};

const INTERRUPTED = 'This answer was interrupted before it finished.';
const STANDS_ALONE =
  'Each question is answered on its own; earlier messages are not sent. Name the topic in each question.';

/**
 * Counts the updates that add elements straight into a conversation log, which is a live
 * region where additions are announced, and the log elements taken out of the page.
 */
function watchConversationLog() {
  const records: MutationRecord[] = [];
  const observer = new MutationObserver((batch) => records.push(...batch));
  observer.observe(document.body, { childList: true, subtree: true });
  const isLog = (node: Node): node is Element =>
    node instanceof Element && node.matches('[role="log"]');
  const read = () => {
    records.push(...observer.takeRecords());
    return records;
  };
  return {
    additions: () =>
      read().filter(
        (record) =>
          isLog(record.target) && Array.from(record.addedNodes).some((node) => node instanceof Element)
      ).length,
    removedLogs: () =>
      read().flatMap((record) => Array.from(record.removedNodes).filter(isLog)).length,
    stop: () => observer.disconnect(),
  };
}

const questionInput = () => screen.getByRole('textbox', { name: 'Your question' });

/** Run an interaction that starts a stream and let the stream settle inside act(). */
const settle = (interaction: () => void) =>
  act(async () => {
    interaction();
  });

async function ask(question: string) {
  await userEvent.type(questionInput(), question);
  await settle(() => fireEvent.submit(questionInput().closest('form')!));
}

describe('ChatPage', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockStream.mockReset();
    useAppStore.setState(initialStoreState);
    // The conversations live in a store that outlives the page, and in sessionStorage
    useChatStore.setState({ conversations: {} });
    sessionStorage.clear();
    mockSearchParams = new URLSearchParams();
  });

  describe('Initial Rendering', () => {
    it('renders the chat page header', () => {
      render(<ChatPage />);

      expect(screen.getByRole('heading', { level: 1, name: 'AI Tutor Chat' })).toBeInTheDocument();
    });

    it('renders welcome message when no messages', () => {
      render(<ChatPage />);

      expect(screen.getByText('Welcome to the AI Tutor!')).toBeInTheDocument();
    });

    it('renders example questions', () => {
      render(<ChatPage />);

      expect(
        screen.getByRole('button', {
          name: 'Why was the Spanish-American War significant for U.S. foreign policy?',
        })
      ).toBeInTheDocument();
      for (const question of CHAT_EXAMPLES.us_history) {
        expect(screen.getByRole('button', { name: question })).toBeInTheDocument();
      }
      // The tracked failure of #340 is not offered
      expect(screen.queryByText('What caused the American Revolution?')).not.toBeInTheDocument();
    });

    it('renders example questions of the current subject', () => {
      useAppStore.setState({ currentSubject: 'economics' });

      render(<ChatPage />);

      expect(screen.getByText('How do supply and demand determine prices?')).toBeInTheDocument();
    });

    it('renders a labelled chat input', () => {
      render(<ChatPage />);

      expect(questionInput()).toHaveAttribute('placeholder', 'Ask a question...');
      expect(screen.getByRole('button', { name: /send/i })).toBeInTheDocument();
    });

    it('renders a labelled KG expansion toggle', () => {
      render(<ChatPage />);

      expect(screen.getByRole('checkbox', { name: 'KG Expansion' })).toBeInTheDocument();
    });

    it('renders the conversation as a polite live region', () => {
      render(<ChatPage />);

      const log = screen.getByRole('log', { name: 'Conversation' });
      expect(log).toHaveAttribute('aria-live', 'polite');
      expect(log).toHaveAttribute('aria-busy', 'false');
    });
  });

  // #356: the page looks like a conversation, but only the question is sent
  describe('Each question stands alone', () => {
    it('says so under the question box before the first question, as its description', () => {
      render(<ChatPage />);

      expect(screen.getByText('Welcome to the AI Tutor!')).toBeInTheDocument();
      expect(screen.getByText(STANDS_ALONE)).toBeVisible();
      expect(questionInput()).toHaveAccessibleDescription(STANDS_ALONE);
      // The placeholder stays neutral: it suggests no follow-up
      expect(questionInput()).toHaveAttribute('placeholder', 'Ask a question...');
    });

    it('sends a second question without the earlier messages, and keeps saying so', async () => {
      mockStreamResponse({ answer: 'A 1765 tax on printed paper in the colonies.' });
      render(<ChatPage />);

      await ask('What was the Stamp Act?');
      await screen.findByText('A 1765 tax on printed paper in the colonies.');
      await ask('Why did colonists protest?');

      await waitFor(() => expect(mockStream).toHaveBeenCalledTimes(2));
      // What the hint says: the request is the question and its settings, nothing earlier
      expect(mockStream.mock.calls[1][0]).toEqual({
        question: 'Why did colonists protest?',
        use_kg_expansion: true,
        top_k: 5,
      });
      expect(questionInput()).toHaveAccessibleDescription(STANDS_ALONE);
    });
  });

  describe('KG Expansion Toggle', () => {
    it('has KG expansion enabled by default', () => {
      render(<ChatPage />);

      expect(screen.getByRole('checkbox', { name: 'KG Expansion' })).toBeChecked();
    });

    it('toggles KG expansion from its label', () => {
      render(<ChatPage />);

      fireEvent.click(screen.getByText('KG Expansion'));

      expect(screen.getByRole('checkbox', { name: 'KG Expansion' })).not.toBeChecked();
    });

    it('sends the KG expansion setting with the question', async () => {
      mockStreamResponse({ answer: 'Answer' });
      render(<ChatPage />);
      fireEvent.click(screen.getByRole('checkbox', { name: 'KG Expansion' }));

      await ask('Why?');

      await waitFor(() => expect(mockStream).toHaveBeenCalled());
      expect(mockStream.mock.calls[0][0]).toEqual({ question: 'Why?', use_kg_expansion: false, top_k: 5 });
    });
  });

  describe('Sending Messages', () => {
    it('sends message when form is submitted', async () => {
      mockStreamResponse({ answer: 'Test answer' });

      render(<ChatPage />);

      await userEvent.type(questionInput(), 'What is history?');
      await settle(() => fireEvent.click(screen.getByRole('button', { name: /send/i })));

      await waitFor(() => {
        expect(mockStream).toHaveBeenCalledWith(
          {
            question: 'What is history?',
            use_kg_expansion: true,
            top_k: 5,
          },
          'us_history',
          expect.any(Object),
          expect.any(AbortSignal)
        );
      });
    });

    it('displays the question and the streamed answer', async () => {
      mockStreamResponse({ answer: 'This is the assistant response' });

      render(<ChatPage />);
      await ask('My question');

      expect(await screen.findByText('This is the assistant response')).toBeInTheDocument();
      expect(screen.getByText('My question')).toBeInTheDocument();
    });

    it('clears input after sending', async () => {
      mockStreamResponse({ answer: 'Test answer' });

      render(<ChatPage />);
      await ask('My question');

      await waitFor(() => expect(questionInput()).toHaveValue(''));
    });

    it('disables input and marks the conversation busy while loading', async () => {
      mockStreamHanging();

      render(<ChatPage />);
      await ask('My question');

      await waitFor(() => expect(questionInput()).toBeDisabled());
      expect(screen.getByRole('log')).toHaveAttribute('aria-busy', 'true');
    });

    it('shows thinking indicator while waiting for response', async () => {
      mockStreamHanging();

      render(<ChatPage />);
      await ask('My question');

      expect(await screen.findByText('Thinking...')).toBeInTheDocument();
    });

    it('does not send empty messages', async () => {
      render(<ChatPage />);

      const sendButton = screen.getByRole('button', { name: /send/i });
      expect(sendButton).toBeDisabled();
      fireEvent.submit(questionInput().closest('form')!);

      expect(mockStream).not.toHaveBeenCalled();
    });

    it('does not send whitespace-only messages', async () => {
      render(<ChatPage />);

      await userEvent.type(questionInput(), '   ');

      expect(screen.getByRole('button', { name: /send/i })).toBeDisabled();
    });

    it('cancels the stream when the page is left', async () => {
      mockStreamHanging();
      const { unmount } = render(<ChatPage />);
      await ask('My question');
      await waitFor(() => expect(mockStream).toHaveBeenCalled());
      const signal: AbortSignal = mockStream.mock.calls[0][3];

      unmount();

      expect(signal.aborted).toBe(true);
    });
  });

  describe('Question in the URL', () => {
    it('asks the question once on load', async () => {
      mockSearchParams.set('question', 'Explain the Constitution');
      mockStreamResponse({ answer: 'The Constitution is...' });

      render(<ChatPage />);

      expect(await screen.findByText('The Constitution is...')).toBeInTheDocument();
      expect(screen.getByText('Explain the Constitution')).toBeInTheDocument();
      expect(mockStream).toHaveBeenCalledTimes(1);
    });

    it('does not ask when the page is left right away', () => {
      jest.useFakeTimers();
      try {
        mockSearchParams.set('question', 'Explain the Constitution');
        const { unmount } = render(<ChatPage />);

        unmount();
        act(() => jest.runOnlyPendingTimers());

        expect(mockStream).not.toHaveBeenCalled();
        expect(mockReplace).not.toHaveBeenCalled();
      } finally {
        jest.useRealTimers();
      }
    });

    // #373 (C061): the conversation is kept, so the question must not stay in the URL
    it('takes the question out of the URL once it is asked', async () => {
      mockSearchParams.set('question', 'Explain the Constitution');
      mockStreamResponse({ answer: 'The Constitution is...' });

      render(
        <StrictMode>
          <ChatPage />
        </StrictMode>
      );

      expect(await screen.findByText('The Constitution is...')).toBeInTheDocument();
      expect(mockStream).toHaveBeenCalledTimes(1);
      expect(mockReplace).toHaveBeenCalledTimes(1);
      expect(mockReplace).toHaveBeenCalledWith('/chat', { scroll: false });
    });

    it('keeps the other parameters in the URL', async () => {
      mockSearchParams = new URLSearchParams({ from: 'home', question: 'Explain the Constitution' });
      mockStreamResponse({ answer: 'The Constitution is...' });

      render(<ChatPage />);

      expect(await screen.findByText('The Constitution is...')).toBeInTheDocument();
      expect(mockReplace).toHaveBeenCalledWith('/chat?from=home', { scroll: false });
    });

    it('asks nothing again when the page is opened again, as on Back or a reload', async () => {
      // The router updates the URL that the page reads
      mockReplace.mockImplementation((url: string) => {
        mockSearchParams = new URLSearchParams(url.split('?')[1] ?? '');
      });
      mockSearchParams.set('question', 'Explain the Constitution');
      mockStreamResponse({ answer: 'The Constitution is...' });

      const { unmount } = render(<ChatPage />);
      expect(await screen.findByText('The Constitution is...')).toBeInTheDocument();
      unmount();

      render(<ChatPage />);

      expect(await screen.findByText('The Constitution is...')).toBeInTheDocument();
      // Give a question from the URL the time to be asked (it is deferred to a task)
      await act(() => new Promise((resolve) => setTimeout(resolve, 10)));
      expect(screen.getAllByText('Explain the Constitution')).toHaveLength(1);
      expect(screen.getAllByText('The Constitution is...')).toHaveLength(1);
      expect(mockStream).toHaveBeenCalledTimes(1);
    });
  });

  describe('Example Questions', () => {
    it('sends example question when clicked', async () => {
      mockStreamResponse({ answer: 'Colonists protested the Tea Act of 1773...' });

      render(<ChatPage />);

      await settle(() =>
        fireEvent.click(
          screen.getByRole('button', { name: 'Why did colonists protest with the Boston Tea Party?' })
        )
      );

      await waitFor(() => {
        expect(mockStream).toHaveBeenCalledWith(
          {
            question: 'Why did colonists protest with the Boston Tea Party?',
            use_kg_expansion: true,
            top_k: 5,
          },
          'us_history',
          expect.any(Object),
          expect.any(AbortSignal)
        );
      });
    });
  });

  describe('Error Handling', () => {
    it('shows the backend error with a retry action', async () => {
      mockStreamError('LLM service temporarily unavailable');

      render(<ChatPage />);
      await ask('My question');

      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(
        'Sorry, I encountered an error: LLM service temporarily unavailable.'
      );
      expect(questionInput()).toBeEnabled();
    });

    it('answers the question again on retry', async () => {
      mockStreamError('LLM service temporarily unavailable');
      render(<ChatPage />);
      await ask('My question');
      await screen.findByRole('alert');

      mockStreamResponse({ answer: 'Second time lucky' });
      await settle(() => fireEvent.click(screen.getByRole('button', { name: 'Retry' })));

      expect(await screen.findByText('Second time lucky')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(mockStream).toHaveBeenCalledTimes(2);
      expect(mockStream.mock.calls[1][0]).toEqual(
        expect.objectContaining({ question: 'My question' })
      );
      // The question is not repeated in the conversation
      expect(screen.getAllByText('My question')).toHaveLength(1);
    });

    it('keeps a partial answer when the stream fails midway', async () => {
      mockStream.mockImplementation(
        async (_request: unknown, _subject: unknown, callbacks: StreamCallbacks) => {
          callbacks.onToken?.('Partial answer');
          throw new ApiError('stream', 'An error occurred during streaming');
        }
      );

      render(<ChatPage />);
      await ask('My question');

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Sorry, I encountered an error: An error occurred during streaming.'
      );
      expect(screen.getByText('Partial answer')).toBeInTheDocument();
    });

    it('describes unexpected errors generically', async () => {
      mockStream.mockRejectedValue(new TypeError('boom'));

      render(<ChatPage />);
      await ask('My question');

      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Sorry, I encountered an error: Something went wrong. Please try again.'
      );
    });
  });

  describe('Response Display', () => {
    it('lists the graph concepts used for retrieval and the related ones', async () => {
      mockStreamResponse({
        answer: 'Answer',
        expanded_concepts: ['Concept 1', 'Concept 2'],
        related_concepts: ['Neighbour 1'],
      });

      render(<ChatPage />);
      await ask('Question');

      const used = await screen.findByRole('list', { name: 'Used for retrieval (2)' });
      expect(within(used).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
        'Concept 1',
        'Concept 2',
      ]);
      const related = screen.getByRole('list', { name: 'Related in the graph (1) · not searched' });
      expect(within(related).getByText('Neighbour 1')).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
    });

    it('shows the first eight related concepts until asked for the rest', async () => {
      const related = Array.from({ length: 11 }, (_, index) => `Neighbour ${index + 1}`);
      mockStreamResponse({ answer: 'Answer', expanded_concepts: ['Concept 1'], related_concepts: related });

      render(<ChatPage />);
      await ask('Question');

      const list = await screen.findByRole('list', { name: /^Related in the graph \(11\)/ });
      expect(within(list).getAllByRole('listitem')).toHaveLength(8);
      expect(within(list).queryByText('Neighbour 9')).not.toBeInTheDocument();

      const more = screen.getByRole('button', { name: 'Show 3 more' });
      expect(more).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(more);

      expect(within(list).getAllByRole('listitem')).toHaveLength(11);
      expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute('aria-expanded', 'true');
    });

    it('shows no graph panel without graph concepts', async () => {
      mockStreamResponse({ answer: 'Answer', expanded_concepts: null });

      render(<ChatPage />);
      await ask('Question');

      expect(await screen.findByText('OpenStax US History')).toBeInTheDocument();
      expect(screen.queryByText('Knowledge graph')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'View on Graph' })).not.toBeInTheDocument();
    });

    it('displays attribution and model', async () => {
      mockStreamResponse({ answer: 'Answer', attribution: 'OpenStax US History' });

      render(<ChatPage />);
      await ask('Question');

      expect(await screen.findByText('OpenStax US History')).toBeInTheDocument();
      expect(screen.getByText(/Model: llama3.1:8b/i)).toBeInTheDocument();
    });

    it('renders the answer as Markdown', async () => {
      mockStreamResponse({ answer: '**Taxation** without representation' });

      render(<ChatPage />);
      await ask('Question');

      expect(await screen.findByTestId('markdown')).toHaveTextContent(
        '**Taxation** without representation'
      );
    });
  });

  describe('Retrieval summary', () => {
    it('shows what retrieval did', async () => {
      mockStreamResponse({
        answer: 'Answer',
        kg_expansion_status: 'ok',
        retrieved_count: 2,
        window_expanded_count: 4,
      });

      render(<ChatPage />);
      await ask('Question');

      const badge = await screen.findByText('KG expansion: ok');
      expect(badge).toHaveAttribute('title', expect.stringMatching(/knowledge graph/));
      expect(screen.getByText('2 chunks retrieved')).toBeInTheDocument();
      expect(screen.getByText('· 4 after window expansion')).toBeInTheDocument();
    });

    it('omits the badge and the window count when the metadata has neither', async () => {
      mockStreamResponse({ answer: 'Answer', retrieved_count: 1 });

      render(<ChatPage />);
      await ask('Question');

      expect(await screen.findByText('1 chunk retrieved')).toBeInTheDocument();
      expect(screen.queryByText(/^KG expansion:/)).not.toBeInTheDocument();
      expect(screen.queryByText(/after window expansion/)).not.toBeInTheDocument();
    });

    it.each([
      ['empty', 'KG expansion: no matches'],
      ['failed', 'KG expansion: failed, plain retrieval'],
      ['disabled', 'KG expansion: off'],
    ] as const)('describes the %s status', async (status, label) => {
      mockStreamResponse({ answer: 'Answer', kg_expansion_status: status });

      render(<ChatPage />);
      await ask('Question');

      expect(await screen.findByText(label)).toBeInTheDocument();
    });
  });

  describe('Sources Display', () => {
    const sources: Source[] = [
      {
        text: 'Source content here',
        score: 0.95,
        module_title: 'Imperial Reforms and Colonial Protests, 1763-1774 - The Stamp Act',
        chapter: 'Imperial Reforms and Colonial Protests, 1763-1774',
        section: 'The Stamp Act',
      },
    ];

    it('opens the text of a source from its chip', async () => {
      mockStreamResponse({ answer: 'Answer', sources, retrieved_count: 1 });

      render(<ChatPage />);
      await ask('Question');

      const chip = await screen.findByRole('button', { name: /^Source 1/ });
      expect(chip).toHaveAccessibleName('Source 1 The Stamp Act');
      expect(chip).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByText('Source content here')).not.toBeInTheDocument();
      fireEvent.click(chip);

      expect(chip).toHaveAttribute('aria-expanded', 'true');
      const text = screen.getByText('Source content here');
      expect(text.closest('div')).toHaveAttribute('id', chip.getAttribute('aria-controls'));
      expect(
        screen.getByText('Imperial Reforms and Colonial Protests, 1763-1774')
      ).toBeInTheDocument();
      expect(screen.getByText('The Stamp Act')).toBeInTheDocument();
      // The retrieval score is not shown: with hybrid retrieval it is not a percentage
      expect(screen.queryByText(/95%/)).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Show full text' })).not.toBeInTheDocument();

      fireEvent.click(chip);
      expect(chip).toHaveAttribute('aria-expanded', 'false');
      expect(screen.queryByText('Source content here')).not.toBeInTheDocument();
    });

    it('opens one source at a time', async () => {
      mockStreamResponse({
        answer: 'Answer',
        sources: [...sources, { text: 'Second source', score: 0.8, section: 'The Tea Act' }],
        retrieved_count: 2,
      });

      render(<ChatPage />);
      await ask('Question');

      fireEvent.click(await screen.findByRole('button', { name: /^Source 1/ }));
      fireEvent.click(screen.getByRole('button', { name: /^Source 2/ }));

      expect(screen.getByRole('button', { name: /^Source 1/ })).toHaveAttribute(
        'aria-expanded',
        'false'
      );
      expect(screen.getByRole('button', { name: /^Source 2/ })).toHaveAttribute(
        'aria-expanded',
        'true'
      );
      expect(screen.queryByText('Source content here')).not.toBeInTheDocument();
      expect(screen.getByText('Second source')).toBeInTheDocument();
    });

    it('trims a long source text until the full text is asked for', async () => {
      const longText = '0123456789'.repeat(26); // 260 characters
      const preview = `${'0123456789'.repeat(24)}…`;
      mockStreamResponse({
        answer: 'Answer',
        sources: [{ ...sources[0], text: longText }],
        retrieved_count: 1,
      });

      render(<ChatPage />);
      await ask('Question');

      fireEvent.click(await screen.findByRole('button', { name: /^Source 1/ }));
      expect(screen.getByText(preview)).toBeInTheDocument();
      expect(screen.queryByText(longText)).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Show full text' }));
      expect(screen.getByText(longText)).toBeInTheDocument();

      fireEvent.click(screen.getByRole('button', { name: 'Show less' }));
      expect(screen.getByText(preview)).toBeInTheDocument();
    });
  });

  describe('Source titles', () => {
    it('shows the section alone for a source outside any chapter', async () => {
      mockStreamResponse({
        answer: 'Answer',
        sources: [
          {
            text: 'Preface text',
            module_title: 'Preface',
            chapter: null,
            section: 'Preface',
            score: 0.5,
          },
        ],
        retrieved_count: 1,
      });

      render(<ChatPage />);
      await ask('Question');

      expect(
        await screen.findByRole('button', { name: 'Source 1 Preface' })
      ).toBeInTheDocument();
    });

    it('falls back to the module title when a source has no chapter or section', async () => {
      mockStreamResponse({
        answer: 'Answer',
        sources: [{ text: 'Old index text', module_title: 'US History - m49990', score: 0.5 }],
        retrieved_count: 1,
      });

      render(<ChatPage />);
      await ask('Question');

      expect(
        await screen.findByRole('button', { name: 'Source 1 US History - m49990' })
      ).toBeInTheDocument();
    });
  });

  describe('View on Graph', () => {
    it('navigates to graph page with the used and related concepts highlighted', async () => {
      mockStreamResponse({
        answer: 'Answer',
        expanded_concepts: ['Concept 1'],
        related_concepts: ['Neighbour 1', 'Concept 1'],
      });

      render(<ChatPage />);
      await ask('Question');

      fireEvent.click(await screen.findByRole('button', { name: 'View on Graph' }));

      expect(mockPush).toHaveBeenCalledWith('/graph');
      expect(useAppStore.getState().highlightedConcepts).toEqual(['Concept 1', 'Neighbour 1']);
    });
  });

  describe('Store Integration', () => {
    it('updates highlighted concepts and the last query in store', async () => {
      mockStreamResponse({ answer: 'Answer', expanded_concepts: ['Concept A', 'Concept B'] });

      render(<ChatPage />);
      await ask('My test query');

      await waitFor(() => {
        expect(useAppStore.getState()).toMatchObject({
          highlightedConcepts: ['Concept A', 'Concept B'],
          lastQuery: 'My test query',
        });
      });
    });
  });

  describe('Conversation kept in the tab (#355)', () => {
    it('restores the conversation saved in this tab', async () => {
      saveConversations({ us_history: [stampActQuestion, stampActAnswer] });

      render(<ChatPage />);

      const log = screen.getByRole('log', { name: 'Conversation' });
      expect(within(log).getByText('What was the Stamp Act?')).toBeInTheDocument();
      expect(within(log).getByText('A 1765 tax on printed paper in the colonies.')).toBeInTheDocument();
      expect(within(log).getByText('KG expansion: ok')).toBeInTheDocument();
      expect(within(log).getByRole('button', { name: 'Source 1 The Stamp Act' })).toBeInTheDocument();
      expect(within(log).getByRole('button', { name: 'View on Graph' })).toBeInTheDocument();
      expect(screen.queryByText('Welcome to the AI Tutor!')).not.toBeInTheDocument();
      expect(screen.queryByText(INTERRUPTED)).not.toBeInTheDocument();
      expect(mockStream).not.toHaveBeenCalled();

      // A new question continues the restored conversation
      mockStreamResponse({ answer: 'They boycotted British goods.' });
      await ask('How did the colonists respond?');

      expect(await within(log).findByText('They boycotted British goods.')).toBeInTheDocument();
      expect(within(log).getByText('A 1765 tax on printed paper in the colonies.')).toBeInTheDocument();
      expect(useChatStore.getState().conversations.us_history.map((message) => message.id)).toEqual([
        1, 2, 3, 4,
      ]);
    });

    it('restores the conversation in a new log, so that it is not announced as new', async () => {
      saveConversations({ us_history: [stampActQuestion, stampActAnswer] });
      // As after a reload: the first render comes before the restore
      const hydrated = jest.spyOn(useChatStore.persist, 'hasHydrated').mockReturnValue(false);
      const conversationLog = watchConversationLog();
      try {
        render(<ChatPage />);

        const log = screen.getByRole('log', { name: 'Conversation' });
        expect(within(log).getByText('What was the Stamp Act?')).toBeInTheDocument();
        expect(conversationLog.additions()).toBe(0);
        // The empty log of the first render was replaced
        expect(conversationLog.removedLogs()).toBe(1);

        // A message asked afterwards is added to the log
        mockStreamResponse({ answer: 'They boycotted British goods.' });
        await ask('How did the colonists respond?');
        expect(await within(log).findByText('They boycotted British goods.')).toBeInTheDocument();
        expect(conversationLog.additions()).toBeGreaterThan(0);
      } finally {
        conversationLog.stop();
        hydrated.mockRestore();
      }
    });

    it('shows an answer cut off by a reload as interrupted, and Retry asks it again', async () => {
      useAppStore.setState({ currentSubject: 'economics' });
      saveConversations({
        economics: [
          gdpQuestion,
          gdpAnswer,
          { role: 'user', content: 'What causes inflation?' },
          {
            role: 'assistant',
            content: 'Inflation rises when',
            question: 'What causes inflation?',
            isStreaming: true,
          },
        ],
      });

      render(<ChatPage />);

      expect(screen.getByText('Inflation rises when')).toBeInTheDocument();
      expect(screen.getByText(INTERRUPTED)).toBeInTheDocument();
      expect(screen.getByRole('log')).toHaveAttribute('aria-busy', 'false');
      expect(questionInput()).toBeEnabled();

      mockStreamResponse({ answer: 'Too much money chasing too few goods.' });
      await settle(() => fireEvent.click(screen.getByRole('button', { name: 'Retry' })));

      expect(await screen.findByText('Too much money chasing too few goods.')).toBeInTheDocument();
      expect(screen.queryByText(INTERRUPTED)).not.toBeInTheDocument();
      expect(screen.queryByText('Inflation rises when')).not.toBeInTheDocument();
      expect(mockStream).toHaveBeenCalledTimes(1);
      expect(mockStream.mock.calls[0][0]).toEqual(
        expect.objectContaining({ question: 'What causes inflation?' })
      );
      expect(mockStream.mock.calls[0][1]).toBe('economics');
      // The answer is replaced in place: the question is not repeated
      expect(screen.getAllByText('What causes inflation?')).toHaveLength(1);
      expect(screen.getByText('The value of all final goods and services produced in a year.')).toBeInTheDocument();
    });

    it('keeps the conversation when the page is left and opened again', async () => {
      mockStreamResponse({ answer: 'Test answer', expanded_concepts: ['Stamp Act'] });
      const { unmount } = render(<ChatPage />);
      await ask('My question');
      await screen.findByText('Test answer');

      unmount();
      render(<ChatPage />);

      expect(screen.getByText('My question')).toBeInTheDocument();
      expect(screen.getByText('Test answer')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'View on Graph' })).toBeInTheDocument();
      expect(mockStream).toHaveBeenCalledTimes(1);
    });

    it('marks an answer cut off by leaving the page as interrupted', async () => {
      mockStreamCutOff('Partial answer');
      const { unmount } = render(<ChatPage />);
      await ask('My question');
      await screen.findByText('Partial answer');

      await act(async () => unmount());
      render(<ChatPage />);

      expect(screen.getByText('Partial answer')).toBeInTheDocument();
      expect(screen.getByText(INTERRUPTED)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
      expect(questionInput()).toBeEnabled();
      expect(savedConversation().us_history[1]).toEqual(
        expect.objectContaining({ content: 'Partial answer', isStreaming: false, interrupted: true })
      );
    });

    it('marks an answer cut off by a reload as interrupted, not as failed', async () => {
      // The browser cancels the request on a reload; the page aborts it first on beforeunload
      mockStreamCutOff('Partial answer');
      render(<ChatPage />);
      await ask('My question');
      await screen.findByText('Partial answer');

      await act(async () => {
        window.dispatchEvent(new Event('beforeunload'));
      });

      expect(screen.getByText(INTERRUPTED)).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(savedConversation().us_history[1]).toEqual(
        expect.objectContaining({ content: 'Partial answer', interrupted: true })
      );
    });

    it('listens for beforeunload only while an answer streams', async () => {
      const added = jest.spyOn(window, 'addEventListener');
      const removed = jest.spyOn(window, 'removeEventListener');
      const beforeUnload = (spy: jest.SpyInstance) =>
        spy.mock.calls.filter(([type]) => type === 'beforeunload');
      try {
        let finishStream!: () => void;
        mockStream.mockImplementation(
          () =>
            new Promise<void>((resolve) => {
              finishStream = resolve;
            })
        );
        render(<ChatPage />);
        expect(beforeUnload(added)).toHaveLength(0);

        await ask('My question');
        expect(beforeUnload(added)).toHaveLength(1);
        expect(beforeUnload(removed)).toHaveLength(0);

        await act(async () => finishStream());
        expect(beforeUnload(removed)).toHaveLength(1);
        expect(beforeUnload(removed)[0][1]).toBe(beforeUnload(added)[0][1]);
      } finally {
        added.mockRestore();
        removed.mockRestore();
      }
    });

    it("shows the current subject's conversation", () => {
      saveConversations({
        us_history: [stampActQuestion, stampActAnswer],
        economics: [gdpQuestion, gdpAnswer],
      });

      render(<ChatPage />);
      expect(screen.getByText('What was the Stamp Act?')).toBeInTheDocument();
      expect(screen.queryByText('What is GDP?')).not.toBeInTheDocument();
      const usHistoryLog = screen.getByRole('log', { name: 'Conversation' });
      const conversationLog = watchConversationLog();

      try {
        act(() => useAppStore.getState().setCurrentSubject('economics'));

        expect(screen.getByText('What is GDP?')).toBeInTheDocument();
        expect(screen.queryByText('What was the Stamp Act?')).not.toBeInTheDocument();
        // In a new log, so that the other subject's conversation is not announced as new
        expect(screen.getByRole('log', { name: 'Conversation' })).not.toBe(usHistoryLog);
        expect(conversationLog.removedLogs()).toBe(1);
        expect(conversationLog.additions()).toBe(0);
      } finally {
        conversationLog.stop();
      }
    });
  });

  describe('New conversation', () => {
    it('is offered once there is a conversation', async () => {
      mockStreamResponse({ answer: 'Test answer' });
      render(<ChatPage />);
      expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument();

      await ask('My question');

      expect(screen.getByRole('button', { name: 'New conversation' })).toBeInTheDocument();
    });

    it('clears the conversation after confirmation and moves focus to the question box', async () => {
      saveConversations({
        us_history: [stampActQuestion, stampActAnswer],
        economics: [gdpQuestion, gdpAnswer],
      });
      render(<ChatPage />);
      const newConversation = screen.getByRole('button', { name: 'New conversation' });

      await userEvent.click(newConversation);
      const dialog = screen.getByRole('dialog', { name: 'Start a new conversation?' });
      expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus();
      await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));

      // Cancel keeps the conversation and returns focus to the button
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.getByText('What was the Stamp Act?')).toBeInTheDocument();
      expect(newConversation).toHaveFocus();

      await userEvent.click(newConversation);
      await userEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));

      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(screen.getByText('Welcome to the AI Tutor!')).toBeInTheDocument();
      expect(screen.queryByText('What was the Stamp Act?')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument();
      expect(questionInput()).toHaveFocus();
      // Cleared in the tab's storage too; the other subject's conversation is kept
      expect(Object.keys(savedConversation())).toEqual(['economics']);
    });

    it('stops an answer that is still streaming', async () => {
      mockStreamCutOff('Partial answer');
      render(<ChatPage />);
      await ask('My question');
      await screen.findByText('Partial answer');
      const signal: AbortSignal = mockStream.mock.calls[0][3];

      await userEvent.click(screen.getByRole('button', { name: 'New conversation' }));
      await userEvent.click(screen.getByRole('button', { name: 'Clear conversation' }));

      expect(signal.aborted).toBe(true);
      expect(screen.getByText('Welcome to the AI Tutor!')).toBeInTheDocument();
      expect(screen.queryByText('Partial answer')).not.toBeInTheDocument();
      expect(screen.getByRole('log')).toHaveAttribute('aria-busy', 'false');
      expect(questionInput()).toBeEnabled();
      expect(questionInput()).toHaveFocus();
      expect(savedConversation()).toEqual({});
    });
  });
});
