'use client';

import { Suspense, useEffect, useEffectEvent, useId, useRef, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { apiClient } from '@/lib/api-client';
import { describeError, isAbortError } from '@/lib/api-errors';
import { examplesFor } from '@/lib/examples';
import type { KGExpansionStatus, QuestionResponse, Source, StreamMetadata } from '@/lib/types';
import {
  Send,
  Loader2,
  Network,
  ExternalLink,
  MapPin,
  AlertCircle,
  RefreshCw,
  Cpu,
  MessageSquarePlus,
} from 'lucide-react';
import { conversationOf, useAppStore, useChatStore, type ChatMessage } from '@/lib/store';
import Dialog from '@/components/Dialog';
import MarkdownContent from '@/components/MarkdownContent';
import PageHeader from '@/components/PageHeader';

/** The page fills the viewport below the nav bar; the conversation scrolls inside it. */
const PAGE_HEIGHT = 'h-[calc(100dvh-theme(spacing.nav))]';

const withoutFinalPeriod = (text: string) => text.replace(/\.+$/, '');

type GraphConceptFields = Pick<QuestionResponse, 'expanded_concepts' | 'related_concepts'>;

/** Concepts to highlight on the graph: the ones retrieval used, then their neighbours. */
const graphConcepts = (response: GraphConceptFields) => [
  ...new Set([...(response.expanded_concepts ?? []), ...(response.related_concepts ?? [])]),
];

function TypingIndicator() {
  return (
    <div className="flex justify-start">
      <div className="max-w-3xl rounded-lg px-6 py-4 bg-white border border-gray-200 shadow-sm">
        <div className="flex items-center gap-3">
          <div className="flex gap-1" aria-hidden="true">
            <span className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '0ms' }} />
            <span className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '150ms' }} />
            <span className="w-2 h-2 bg-gray-400 rounded-full animate-bounce" style={{ animationDelay: '300ms' }} />
          </div>
          <span className="text-sm text-gray-500">Thinking...</span>
        </div>
      </div>
    </div>
  );
}

function ChatPageContent() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const initialQuestion = searchParams.get('question');

  const [input, setInput] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [isThinking, setIsThinking] = useState(false);
  const [useKgExpansion, setUseKgExpansion] = useState(true);
  const [confirmingNewConversation, setConfirmingNewConversation] = useState(false);
  // Incremented to move focus to the question box once the page has re-rendered
  const [inputFocusRequest, setInputFocusRequest] = useState(0);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const newConversationTitleId = useId();
  const standAloneHintId = useId();

  // Zustand store for cross-page state
  const currentSubject = useAppStore((state) => state.currentSubject);
  const setLastQuery = useAppStore((state) => state.setLastQuery);
  const setHighlightedConcepts = useAppStore((state) => state.setHighlightedConcepts);

  // The current subject's conversation, kept in the tab across navigation and reloads
  const messages = useChatStore((state) => conversationOf(state.conversations, currentSubject));
  const addExchange = useChatStore((state) => state.addExchange);
  const updateMessage = useChatStore((state) => state.updateMessage);
  const clearConversation = useChatStore((state) => state.clearConversation);

  // Restore the conversations saved in this tab after the first render, which has to match
  // the server-rendered page (no conversation). Conversations already in memory are kept.
  // sessionStorage is synchronous, so the restore is done when rehydrate() returns. Until
  // then the welcome screen waits, so that a reload does not show it before the conversation.
  const [restored, setRestored] = useState(() => useChatStore.persist.hasHydrated());
  useEffect(() => {
    void useChatStore.persist.rehydrate();
    setRestored(true);
  }, []);

  // The conversation log is a live region, where added messages are announced. A reload first
  // renders an empty log. The restored conversation then comes in a new log element instead
  // of being added to that one, and so does another subject's conversation: only the messages
  // that arrive later are additions.
  const logKey = restored ? `conversation-${currentSubject}` : 'restoring';

  // Abort any in-flight stream on unmount
  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  // A reload or leaving the site also cancels the request, but the stream then fails as a
  // network error (in Chromium before `pagehide` fires). Aborting it on `beforeunload` keeps
  // the answer as interrupted, not as failed; `pagehide` covers browsers that skip
  // `beforeunload`. Only while an answer streams: a `beforeunload` listener can keep a page
  // out of the back/forward cache.
  useEffect(() => {
    if (!isLoading) return;
    const abortStream = () => abortControllerRef.current?.abort();
    window.addEventListener('beforeunload', abortStream);
    window.addEventListener('pagehide', abortStream);
    return () => {
      window.removeEventListener('beforeunload', abortStream);
      window.removeEventListener('pagehide', abortStream);
    };
  }, [isLoading]);

  useEffect(() => {
    if (inputFocusRequest > 0) inputRef.current?.focus();
  }, [inputFocusRequest]);

  // Keep the newest message in view by scrolling the log itself: scrollIntoView on an end
  // marker also scrolls the window, which left a blank page after long answers (#341). A new
  // log element starts at the top, so a change of `logKey` scrolls too.
  useEffect(() => {
    const log = logRef.current;
    if (log) {
      log.scrollTop = log.scrollHeight;
    }
  }, [logKey, messages, isThinking]);

  /** Stream the answer to `question` into the assistant message `assistantId` of `subject`. */
  const streamAnswer = async (subject: string, assistantId: number, question: string) => {
    // Abort any previous stream
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setIsLoading(true);
    setIsThinking(true);

    // Metadata to collect during streaming
    let metadata = null as StreamMetadata | null;

    try {
      await apiClient.askQuestionStream(
        {
          question,
          use_kg_expansion: useKgExpansion,
          top_k: 5,
        },
        subject,
        {
          onMetadata: (data) => {
            metadata = data;
            setIsThinking(false);

            // Store the graph concepts for cross-page highlighting
            const concepts = graphConcepts(data);
            if (concepts.length > 0) {
              setHighlightedConcepts(concepts);
            }
            setLastQuery(question);
          },
          onToken: (token) => {
            setIsThinking(false);
            updateMessage(subject, assistantId, (message) => ({
              ...message,
              content: message.content + token,
            }));
          },
        },
        controller.signal
      );

      // Finalize the streamed message with the full response metadata
      updateMessage(subject, assistantId, (message) => ({
        ...message,
        isStreaming: false,
        response: {
          question,
          answer: message.content,
          sources: metadata?.sources ?? [],
          expanded_concepts: metadata?.expanded_concepts ?? null,
          related_concepts: metadata?.related_concepts ?? null,
          kg_expansion_status: metadata?.kg_expansion_status,
          retrieved_count: metadata?.retrieved_count ?? 0,
          window_expanded_count: metadata?.window_expanded_count ?? null,
          model: metadata?.model ?? '',
          attribution: metadata?.attribution ?? '',
        },
      }));
    } catch (error) {
      // A newer question, a new conversation or leaving the page cancelled this stream: the
      // answer keeps what arrived and is marked as interrupted, never as complete
      const interrupted = isAbortError(error);
      updateMessage(subject, assistantId, (message) => ({
        ...message,
        isStreaming: false,
        ...(interrupted ? { interrupted: true } : { error: describeError(error) }),
      }));
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
        setIsLoading(false);
        setIsThinking(false);
      }
    }
  };

  const handleAskQuestion = (question: string) => {
    const text = question.trim();
    if (!text) return;

    const assistantId = addExchange(currentSubject, text);
    setInput('');
    void streamAnswer(currentSubject, assistantId, text);
  };

  /** Ask the answer's question again, in the same bubble: the question is not repeated. */
  const handleRetry = (message: ChatMessage) => {
    if (!message.question || isLoading) return;
    updateMessage(currentSubject, message.id, (current) => ({
      ...current,
      content: '',
      error: undefined,
      interrupted: undefined,
      response: undefined,
      isStreaming: true,
    }));
    void streamAnswer(currentSubject, message.id, message.question);
  };

  /** Clear the current subject's conversation, stopping an answer that is still streaming. */
  const handleNewConversation = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setIsLoading(false);
    setIsThinking(false);
    clearConversation(currentSubject);
    setConfirmingNewConversation(false);
    // The "New conversation" button is gone with the messages, so the dialog cannot return
    // focus to it: the question box is the next step
    setInputFocusRequest((count) => count + 1);
  };

  // Ask the question from the URL (e.g. "Ask the tutor" links), then take it out of the URL:
  // the conversation is kept, so a reload or Back to `?question=` would ask it again each time
  // (#373). Other parameters stay. Deferred to a task so that the development-mode double mount
  // of StrictMode asks it only once.
  const askInitialQuestion = useEffectEvent((question: string) => {
    handleAskQuestion(question);
    const params = new URLSearchParams(searchParams.toString());
    params.delete('question');
    const query = params.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  });
  useEffect(() => {
    if (!initialQuestion) return;
    const timer = setTimeout(() => askInitialQuestion(initialQuestion), 0);
    return () => clearTimeout(timer);
  }, [initialQuestion]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    handleAskQuestion(input);
  };

  const exampleQuestions = examplesFor('chat', currentSubject);

  return (
    <div className={`flex ${PAGE_HEIGHT} flex-col bg-gray-50`}>
      {/* Header, with "New conversation" once there is one, and the KG expansion toggle: the
          label (and its text) names the checkbox */}
      <PageHeader
        title="AI Tutor Chat"
        maxWidthClassName="max-w-5xl"
        className="shrink-0"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            {/* Icon only on phones, so that it fits beside the toggle */}
            {messages.length > 0 && (
              <button
                type="button"
                onClick={() => setConfirmingNewConversation(true)}
                className="relative inline-flex items-center gap-1.5 rounded-md border border-gray-300 bg-white p-2 text-sm font-medium text-gray-700 hover:bg-gray-50 sm:px-3 sm:py-1.5"
              >
                <MessageSquarePlus className="w-4 h-4" aria-hidden="true" />
                <span className="sr-only sm:not-sr-only">New conversation</span>
              </button>
            )}
            <label className="flex items-center gap-2 cursor-pointer">
              <Network
                className={`w-5 h-5 ${useKgExpansion ? 'text-primary-600' : 'text-gray-400'}`}
                aria-hidden="true"
              />
              <input
                type="checkbox"
                className="sr-only peer"
                checked={useKgExpansion}
                onChange={(e) => setUseKgExpansion(e.target.checked)}
              />
              <span
                aria-hidden="true"
                className="relative w-11 h-6 bg-gray-200 peer-focus-visible:outline-none peer-focus-visible:ring-4 peer-focus-visible:ring-primary-300 rounded-full peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-primary-600"
              ></span>
              <span className="text-sm font-medium text-gray-700">KG Expansion</span>
            </label>
          </div>
        }
      />

      {/* Chat Area: min-h-0 lets the message list scroll instead of growing the page */}
      <main id="main-content" className="flex min-h-0 flex-1 flex-col max-w-5xl mx-auto w-full">
        {/* Messages: a polite live region, busy while an answer streams in. `relative` keeps
            the absolutely positioned sr-only labels inside the log, so they cannot make the
            page taller than the viewport (#341) */}
        <div
          key={logKey}
          ref={logRef}
          role="log"
          aria-live="polite"
          aria-busy={isLoading}
          aria-label="Conversation"
          className="relative flex-1 overflow-y-auto px-4 py-6 space-y-6"
        >
          {/* Nothing until the restore has run, so that a reload does not show the welcome
              screen before the conversation, and the restored messages are not added here */}
          {!restored ? null : messages.length === 0 ? (
            <div className="h-full flex items-center justify-center">
              <div className="text-center max-w-2xl">
                <Network className="w-16 h-16 text-primary-600 mx-auto mb-4" aria-hidden="true" />
                <h2 className="text-2xl font-bold text-gray-900 mb-2">
                  Welcome to the AI Tutor!
                </h2>
                <p className="text-gray-600 mb-6">
                  Ask me anything about your selected subject. I use knowledge graph-aware RAG
                  to provide comprehensive answers with citations from OpenStax textbooks.
                </p>

                {/* Example Questions */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {exampleQuestions.map((q, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => handleAskQuestion(q)}
                      className="px-4 py-3 bg-white border border-gray-200 rounded-lg hover:border-primary-300 hover:shadow-md transition-all text-left text-sm text-gray-700"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            messages.map((message) => (
              <div
                key={message.id}
                className={`flex ${message.role === 'user' ? 'justify-end' : 'justify-start'}`}
              >
                <div
                  className={`max-w-3xl rounded-lg px-6 py-4 ${message.role === 'user'
                      ? 'bg-primary-600 text-white'
                      : 'bg-white border border-gray-200 shadow-sm'
                    }`}
                >
                  {message.role === 'user' ? (
                    <p>{message.content}</p>
                  ) : (
                    <AssistantMessage
                      content={message.content}
                      response={message.response}
                      isStreaming={message.isStreaming}
                      error={message.error}
                      interrupted={message.interrupted}
                      onRetry={message.question ? () => handleRetry(message) : undefined}
                      retryDisabled={isLoading}
                    />
                  )}
                </div>
              </div>
            ))
          )}

          {/* Thinking indicator — shown while retrieving context before tokens start */}
          {isThinking && <TypingIndicator />}
        </div>

        {/* Input Area. Only the question is sent, so the hint says so before the first
            question, and it describes the question box (#356) */}
        <div className="shrink-0 border-t border-gray-200 bg-white px-4 py-4">
          <form onSubmit={handleSubmit} className="flex gap-3">
            <label htmlFor="chat-question" className="sr-only">
              Your question
            </label>
            <input
              ref={inputRef}
              id="chat-question"
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask a question..."
              aria-describedby={standAloneHintId}
              maxLength={500}
              className="min-w-0 flex-1 px-4 py-3 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent"
              disabled={isLoading}
            />
            <button
              type="submit"
              disabled={isLoading || !input.trim()}
              className="px-6 py-3 bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-2"
            >
              <Send className="w-5 h-5" aria-hidden="true" />
              <span>Send</span>
            </button>
          </form>
          <p id={standAloneHintId} className="mt-2 text-xs text-gray-600">
            Each question is answered on its own; earlier messages are not sent. Name the topic
            in each question.
          </p>
        </div>
      </main>

      {confirmingNewConversation && (
        <Dialog
          labelledBy={newConversationTitleId}
          onClose={() => setConfirmingNewConversation(false)}
          panelClassName="w-full max-w-md rounded-lg bg-white p-6 shadow-xl"
        >
          <h2 id={newConversationTitleId} className="text-lg font-semibold text-gray-900">
            Start a new conversation?
          </h2>
          <p className="mt-2 text-sm text-gray-600">
            The questions and answers shown here are cleared and cannot be brought back.
            Conversations in other subjects are kept.
          </p>
          <div className="mt-6 flex justify-end gap-3">
            <button
              type="button"
              onClick={() => setConfirmingNewConversation(false)}
              className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleNewConversation}
              className="rounded-md bg-primary-600 px-4 py-2 text-sm font-medium text-white hover:bg-primary-700"
            >
              Clear conversation
            </button>
          </div>
        </Dialog>
      )}
    </div>
  );
}

/** Pulsing block at the end of the answer while tokens stream in. */
function StreamingCursor() {
  return (
    <span
      className="ml-0.5 inline-block h-5 w-2 animate-pulse bg-primary-500 align-text-bottom"
      aria-hidden="true"
    />
  );
}

// What KG expansion did for the question (the badge's class strings are literal so Tailwind
// generates them)
const KG_STATUS_BADGES: Record<
  KGExpansionStatus,
  { label: string; title: string; className: string }
> = {
  ok: {
    label: 'KG expansion: ok',
    title:
      'Concepts from the question were found in the knowledge graph and added to the keyword search.',
    className: 'rounded-full border px-2 py-0.5 border-emerald-200 bg-emerald-50 text-emerald-700',
  },
  empty: {
    label: 'KG expansion: no matches',
    title: 'No concept from the question was found in the knowledge graph; plain retrieval was used.',
    className: 'rounded-full border px-2 py-0.5 border-gray-200 bg-gray-50 text-gray-600',
  },
  failed: {
    label: 'KG expansion: failed, plain retrieval',
    title: 'The knowledge graph could not be queried, so the answer comes from plain retrieval.',
    className: 'rounded-full border px-2 py-0.5 border-amber-200 bg-amber-50 text-amber-700',
  },
  disabled: {
    label: 'KG expansion: off',
    title: 'KG expansion was turned off for this question.',
    className: 'rounded-full border px-2 py-0.5 border-gray-200 bg-gray-50 text-gray-600',
  },
};

/** One line on what retrieval did: KG expansion outcome, chunk count, window expansion. */
function RetrievalSummary({ response }: { response: QuestionResponse }) {
  // Only untagged builds older than v0.3.0 send no status; an unknown value gets no badge either
  const badge = response.kg_expansion_status
    ? KG_STATUS_BADGES[response.kg_expansion_status]
    : undefined;
  const count = response.retrieved_count;

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-gray-500">
      {badge && (
        <span className={badge.className} title={badge.title}>
          {badge.label}
        </span>
      )}
      <span>{`${count} ${count === 1 ? 'chunk' : 'chunks'} retrieved`}</span>
      {typeof response.window_expanded_count === 'number' && (
        <span>{`· ${response.window_expanded_count} after window expansion`}</span>
      )}
    </div>
  );
}

const SOURCE_PREVIEW_LENGTH = 240;

const sourceTitle = (source: Source) => source.section ?? source.module_title ?? 'Source';
// No score: with hybrid retrieval it is a rank-fusion value (at most about 0.03), not a
// relevance percentage, so the numbering carries the order.

/** Numbered source chips; at most one source's text is open at a time. */
function SourceList({ sources }: { sources: Source[] }) {
  const id = useId();
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [showFull, setShowFull] = useState(false);
  const panelId = (index: number) => `${id}-source-${index}`;

  const toggle = (index: number) => {
    setOpenIndex((current) => (current === index ? null : index));
    setShowFull(false);
  };

  const open = openIndex === null ? undefined : sources[openIndex];
  const isLong = open !== undefined && open.text.length > SOURCE_PREVIEW_LENGTH;
  const text =
    open === undefined
      ? ''
      : isLong && !showFull
        ? `${open.text.slice(0, SOURCE_PREVIEW_LENGTH).trimEnd()}…`
        : open.text;

  return (
    <div>
      <ul aria-label="Sources" className="flex flex-wrap gap-1.5">
        {sources.map((source, index) => {
          const isOpen = openIndex === index;
          return (
            <li key={index}>
              <button
                type="button"
                onClick={() => toggle(index)}
                aria-expanded={isOpen}
                aria-controls={panelId(index)}
                className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-left text-xs transition-colors ${
                  isOpen
                    ? 'border-primary-300 bg-primary-50 text-primary-900'
                    : 'border-gray-200 bg-white text-gray-700 hover:border-gray-300 hover:bg-gray-50'
                }`}
              >
                <span className="sr-only">Source </span>
                <span className="rounded-full bg-gray-100 px-1.5 font-mono text-xs">{index + 1}</span>{' '}
                <span>{sourceTitle(source)}</span>
              </button>
            </li>
          );
        })}
      </ul>

      {open !== undefined && openIndex !== null && (
        <div
          id={panelId(openIndex)}
          className="mt-2 rounded-lg border border-gray-200 bg-gray-50 p-3 text-sm"
        >
          {open.chapter && (
            <div className="mb-2 text-xs font-medium text-gray-600">{open.chapter}</div>
          )}
          <p className="text-gray-700">{text}</p>
          {isLong && (
            <button
              type="button"
              onClick={() => setShowFull((current) => !current)}
              className="mt-2 text-xs font-medium text-primary-700 hover:text-primary-800"
            >
              {showFull ? 'Show less' : 'Show full text'}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Related concepts shown before "Show N more". */
const RELATED_PREVIEW_COUNT = 8;

/** The knowledge graph behind an answer: the concepts retrieval used and their neighbours. */
function GraphConcepts({ response }: { response: QuestionResponse }) {
  const router = useRouter();
  const setHighlightedConcepts = useAppStore((state) => state.setHighlightedConcepts);
  const id = useId();
  const [showAllRelated, setShowAllRelated] = useState(false);

  const used = response.expanded_concepts ?? [];
  const related = response.related_concepts ?? [];
  if (used.length === 0 && related.length === 0) return null;

  const hiddenCount = related.length - RELATED_PREVIEW_COUNT;
  const shownRelated =
    showAllRelated || hiddenCount <= 0 ? related : related.slice(0, RELATED_PREVIEW_COUNT);

  const handleViewOnGraph = () => {
    setHighlightedConcepts(graphConcepts(response));
    router.push('/graph');
  };

  return (
    <div className="mt-4 space-y-2 p-3 bg-blue-50 border border-blue-200 rounded-lg">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Network className="w-4 h-4 text-blue-600" aria-hidden="true" />
          <span className="text-sm font-semibold text-blue-900">Knowledge graph</span>
        </div>
        <button
          type="button"
          onClick={handleViewOnGraph}
          className="flex items-center gap-1 px-2 py-1 text-xs font-medium text-blue-700 hover:text-blue-900 hover:bg-blue-100 rounded transition-colors"
        >
          <MapPin className="w-3 h-3" aria-hidden="true" />
          View on Graph
        </button>
      </div>

      {used.length > 0 && (
        <div>
          <p id={`${id}-used`} className="mb-1 text-xs font-medium text-blue-900">
            {`Used for retrieval (${used.length})`}
          </p>
          <ul aria-labelledby={`${id}-used`} className="flex flex-wrap gap-1.5">
            {used.map((concept) => (
              <li key={concept} className="px-2 py-1 bg-blue-100 text-blue-800 text-xs rounded-full">
                {concept}
              </li>
            ))}
          </ul>
        </div>
      )}

      {related.length > 0 && (
        <div>
          <p id={`${id}-related`} className="mb-1 text-xs font-medium text-blue-900">
            {`Related in the graph (${related.length})`}
            <span className="font-normal text-blue-700"> · not searched</span>
          </p>
          <ul
            id={`${id}-related-list`}
            aria-labelledby={`${id}-related`}
            className="flex flex-wrap gap-1.5"
          >
            {shownRelated.map((concept) => (
              <li
                key={concept}
                className="px-2 py-1 border border-blue-200 bg-white text-blue-700 text-xs rounded-full"
              >
                {concept}
              </li>
            ))}
          </ul>
          {hiddenCount > 0 && (
            <button
              type="button"
              onClick={() => setShowAllRelated((current) => !current)}
              aria-expanded={showAllRelated}
              aria-controls={`${id}-related-list`}
              className="mt-1.5 text-xs font-medium text-blue-700 hover:text-blue-900"
            >
              {showAllRelated ? 'Show fewer' : `Show ${hiddenCount} more`}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// Assistant Message Component with the graph concepts and sources
interface AssistantMessageProps {
  content: string;
  response?: QuestionResponse;
  isStreaming?: boolean;
  error?: string;
  interrupted?: boolean;
  onRetry?: () => void;
  retryDisabled?: boolean;
}

function AssistantMessage({
  content,
  response,
  isStreaming,
  error,
  interrupted,
  onRetry,
  retryDisabled,
}: AssistantMessageProps) {
  return (
    <div className="space-y-4">
      {(content || isStreaming) && (
        <MarkdownContent trailing={isStreaming ? <StreamingCursor /> : undefined}>
          {content}
        </MarkdownContent>
      )}

      {error && (
        <div role="alert" className="flex flex-wrap items-center gap-3">
          <AlertCircle className="w-5 h-5 text-red-500 flex-shrink-0" aria-hidden="true" />
          <p className="flex-1 text-sm text-red-700">
            Sorry, I encountered an error: {withoutFinalPeriod(error)}.
          </p>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              disabled={retryDisabled}
              className="inline-flex items-center gap-1.5 rounded-md border border-red-300 bg-white px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-50 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              Retry
            </button>
          )}
        </div>
      )}

      {/* Cut off before the end (the page was left or reloaded): what arrived stays, marked
          as unfinished, never shown as a complete answer */}
      {interrupted && (
        <div className="flex flex-wrap items-center gap-3">
          <AlertCircle className="w-5 h-5 text-amber-500 flex-shrink-0" aria-hidden="true" />
          <p className="flex-1 text-sm text-amber-800">
            This answer was interrupted before it finished.
          </p>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              disabled={retryDisabled}
              className="inline-flex items-center gap-1.5 rounded-md border border-amber-300 bg-white px-3 py-1.5 text-sm font-medium text-amber-800 hover:bg-amber-50 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <RefreshCw className="w-4 h-4" aria-hidden="true" />
              Retry
            </button>
          )}
        </div>
      )}

      {response && !isStreaming && (
        <>
          <RetrievalSummary response={response} />

          <GraphConcepts response={response} />

          {/* Sources */}
          {response.sources && response.sources.length > 0 && (
            <SourceList sources={response.sources} />
          )}

          {/* Attribution and model */}
          <footer className="mt-3 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-t border-gray-100 pt-2 text-[11px] text-gray-400">
            <span className="inline-flex items-center gap-1">
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
              {response.attribution}
            </span>
            <span className="inline-flex items-center gap-1">
              <Cpu className="h-3 w-3" aria-hidden="true" />
              {`Model: ${response.model}`}
            </span>
          </footer>
        </>
      )}
    </div>
  );
}

export default function ChatPage() {
  return (
    <Suspense fallback={
      <div className={`flex ${PAGE_HEIGHT} items-center justify-center bg-gray-50`}>
        <div className="flex items-center gap-2" role="status">
          <Loader2 className="w-8 h-8 animate-spin text-primary-600" aria-hidden="true" />
          <span className="text-gray-600">Loading chat...</span>
        </div>
      </div>
    }>
      <ChatPageContent />
    </Suspense>
  );
}
