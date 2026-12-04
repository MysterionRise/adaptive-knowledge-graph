'use client';

import { useEffect, useRef, useState } from 'react';
import { apiClient } from '@/lib/api-client';
import { describeError, isAbortError } from '@/lib/api-errors';
import { examplesFor } from '@/lib/examples';
import {
  formatLatency,
  sharedPassagesText,
  sourceOverlap,
  type SourceOverlap,
} from '@/lib/source-overlap';
import type { QuestionResponse } from '@/lib/types';
import { Loader2, Network, Sparkles } from 'lucide-react';
import { useAppStore } from '@/lib/store';
import ComparisonSourceList from '@/components/ComparisonSourceList';
import ErrorMessage from '@/components/ErrorMessage';
import MarkdownContent from '@/components/MarkdownContent';
import PageHeader from '@/components/PageHeader';

type Variant = 'kg' | 'plain';

type AnswerState =
  | { status: 'loading' }
  /** `latencyMs`: from sending the request to receiving the answer, measured in the browser. */
  | { status: 'success'; response: QuestionResponse; latencyMs: number }
  | { status: 'error'; message: string };

type Answered = Extract<AnswerState, { status: 'success' }>;

const VARIANTS: Variant[] = ['kg', 'plain'];

export default function ComparisonPage() {
  const currentSubject = useAppStore((state) => state.currentSubject);

  return (
    <>
      <PageHeader title="KG-RAG vs Regular RAG Comparison" />

      {/* Main Content: a new subject starts a fresh comparison (and cancels running ones) */}
      <main id="main-content" className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        <ComparisonWorkspace key={currentSubject} subject={currentSubject} />
      </main>
    </>
  );
}

function ComparisonWorkspace({ subject }: { subject: string }) {
  const [question, setQuestion] = useState('');
  const [askedQuestion, setAskedQuestion] = useState('');
  const [answers, setAnswers] = useState<Partial<Record<Variant, AnswerState>>>({});
  const controllersRef = useRef<Partial<Record<Variant, AbortController>>>({});

  // Cancel the answers still being generated when the comparison goes away
  useEffect(() => {
    const controllers = controllersRef.current;
    return () => VARIANTS.forEach((variant) => controllers[variant]?.abort());
  }, []);

  // Both answers are requested at once and shown as soon as each arrives; one failing does
  // not hide the other. The LLM timeout of the API client allows for Ollama queueing them.
  const requestAnswer = async (variant: Variant, text: string) => {
    controllersRef.current[variant]?.abort();
    const controller = new AbortController();
    controllersRef.current[variant] = controller;
    setAnswers((prev) => ({ ...prev, [variant]: { status: 'loading' } }));

    const startedAt = performance.now();
    try {
      const response = await apiClient.askQuestion(
        { question: text, use_kg_expansion: variant === 'kg', top_k: 5 },
        subject,
        { signal: controller.signal }
      );
      const latencyMs = performance.now() - startedAt;
      setAnswers((prev) => ({ ...prev, [variant]: { status: 'success', response, latencyMs } }));
    } catch (error) {
      if (isAbortError(error)) return;
      setAnswers((prev) => ({
        ...prev,
        [variant]: { status: 'error', message: describeError(error) },
      }));
    }
  };

  const handleCompare = (e: React.FormEvent) => {
    e.preventDefault();
    const text = question.trim();
    if (!text) return;

    setAskedQuestion(text);
    VARIANTS.forEach((variant) => void requestAnswer(variant, text));
  };

  const isLoading = VARIANTS.some((variant) => answers[variant]?.status === 'loading');
  const hasResults = VARIANTS.some((variant) => answers[variant] !== undefined);
  const hasAnswer = VARIANTS.some((variant) => answers[variant]?.status === 'success');
  const exampleQuestions = examplesFor('comparison', subject);

  // The sources can be compared once both answers are in
  const kgAnswer = answers.kg?.status === 'success' ? answers.kg : undefined;
  const plainAnswer = answers.plain?.status === 'success' ? answers.plain : undefined;
  const overlap =
    kgAnswer && plainAnswer
      ? sourceOverlap(kgAnswer.response.sources ?? [], plainAnswer.response.sources ?? [])
      : undefined;

  return (
    <>
      {/* Question Input */}
      <div className="bg-white rounded-lg shadow-md p-6 border border-gray-200 mb-8">
        <form onSubmit={handleCompare}>
          <div className="mb-4">
            <label
              htmlFor="question"
              className="block text-sm font-medium text-gray-700 mb-2"
            >
              Ask a question to compare both approaches:
            </label>
            <input
              id="question"
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={`e.g., ${exampleQuestions[0]}`}
              maxLength={500}
              className="w-full px-4 py-3 border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent"
              disabled={isLoading}
            />
          </div>

          {/* Example Questions */}
          <div className="mb-4">
            <p className="text-sm text-gray-600 mb-2">Try these examples:</p>
            <div className="flex flex-wrap gap-2">
              {exampleQuestions.map((q, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => setQuestion(q)}
                  disabled={isLoading}
                  className="px-3 py-1.5 bg-gray-100 text-gray-700 text-sm rounded-full hover:bg-gray-200 disabled:opacity-50 transition-colors"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>

          <button
            type="submit"
            disabled={isLoading || !question.trim()}
            className="w-full px-6 py-3 bg-primary-600 text-white rounded-lg hover:bg-primary-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center justify-center gap-2"
          >
            {isLoading ? (
              <>
                <Loader2 className="w-5 h-5 animate-spin" aria-hidden="true" />
                <span>Comparing...</span>
              </>
            ) : (
              <>
                <Sparkles className="w-5 h-5" aria-hidden="true" />
                <span>Compare Approaches</span>
              </>
            )}
          </button>
        </form>
      </div>

      {/* Overlap of the two answers' sources */}
      {overlap && kgAnswer && plainAnswer && (
        <OverlapSummary overlap={overlap} kg={kgAnswer} plain={plainAnswer} />
      )}

      {/* Comparison Results */}
      {hasResults && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* With KG Expansion */}
          <section
            aria-labelledby="answer-kg-heading"
            className="bg-white rounded-lg shadow-md border-2 border-green-300 overflow-hidden"
          >
            <div className="bg-green-50 border-b border-green-200 px-6 py-4">
              <div className="flex items-center gap-2">
                <Network className="w-5 h-5 text-green-600" aria-hidden="true" />
                <h3 id="answer-kg-heading" className="text-lg font-semibold text-green-900">
                  With KG Expansion
                </h3>
              </div>
              <p className="text-sm text-green-700 mt-1">
                Graph concepts added to the keyword search
              </p>
            </div>
            <div className="p-6">
              <AnswerPanel
                state={answers.kg}
                showKGInfo={true}
                shared={overlap?.kgShared}
                onlyLabel={ONLY_KG_LABEL}
                onlyClassName="border-green-200 bg-green-100 text-green-800"
                spinnerClassName="text-green-600"
                onRetry={() => void requestAnswer('kg', askedQuestion)}
              />
            </div>
          </section>

          {/* Without KG Expansion */}
          <section
            aria-labelledby="answer-plain-heading"
            className="bg-white rounded-lg shadow-md border-2 border-gray-300 overflow-hidden"
          >
            <div className="bg-gray-50 border-b border-gray-200 px-6 py-4">
              <div className="flex items-center gap-2">
                <h3 id="answer-plain-heading" className="text-lg font-semibold text-gray-900">
                  Regular RAG
                </h3>
              </div>
              <p className="text-sm text-gray-700 mt-1">
                The same hybrid search, without the graph
              </p>
            </div>
            <div className="p-6">
              <AnswerPanel
                state={answers.plain}
                showKGInfo={false}
                shared={overlap?.plainShared}
                onlyLabel={ONLY_PLAIN_LABEL}
                onlyClassName="border-amber-200 bg-amber-50 text-amber-800"
                spinnerClassName="text-gray-600"
                onRetry={() => void requestAnswer('plain', askedQuestion)}
              />
            </div>
          </section>
        </div>
      )}

      {/* Explanation */}
      {hasAnswer && (
        <div className="mt-8 bg-blue-50 border border-blue-200 rounded-lg p-6">
          <h3 className="text-lg font-semibold text-blue-900 mb-3">
            How KG Expansion Works
          </h3>
          <div className="space-y-2 text-sm text-blue-800">
            <p>
              With <strong>knowledge graph expansion</strong> on:
            </p>
            <ul className="list-disc list-inside space-y-1 ml-4">
              <li>Concepts named in the question are matched in the subject&apos;s knowledge graph.</li>
              <li>
                The matched concepts are added to the keyword half of the hybrid search; the
                embedding half searches with the question as asked.
              </li>
              <li>
                Their graph neighbours are listed as related concepts but not searched: adding them
                pulled retrieval off-topic in the evaluation.
              </li>
              <li>
                Whether the graph improves answers is measured on a golden question set; Demo Status
                shows the latest run.
              </li>
            </ul>
          </div>
        </div>
      )}
    </>
  );
}

/** Marks of a source only one answer used; the summary counts them in the same words. */
const ONLY_KG_LABEL = 'Only with KG';
const ONLY_PLAIN_LABEL = 'Only without KG';

/** One line on how far the two retrievals differed, and how long each answer took. */
function OverlapSummary({
  overlap,
  kg,
  plain,
}: {
  overlap: SourceOverlap;
  kg: Answered;
  plain: Answered;
}) {
  const kgCount = kg.response.sources?.length ?? 0;
  const plainCount = plain.response.sources?.length ?? 0;
  if (kgCount === 0 && plainCount === 0) return null;

  return (
    <section
      aria-label="Source overlap"
      className="mb-6 rounded-lg border border-gray-200 bg-white px-4 py-3 shadow-sm"
    >
      <p className="text-sm text-gray-800">
        <span className="font-semibold">{sharedPassagesText(overlap, kgCount, plainCount)}</span>
        {' · '}
        <span className="whitespace-nowrap">{`${overlap.onlyKg} only with KG`}</span>
        {' · '}
        <span className="whitespace-nowrap">{`${overlap.onlyPlain} only without KG`}</span>
        {' · '}
        {`answers in ${formatLatency(kg.latencyMs)} with KG, ${formatLatency(plain.latencyMs)} without`}
      </p>
      <p className="mt-1 text-xs text-gray-500">
        Times run from sending the question to the full answer, measured in this browser. Both
        questions go out together, so a model that answers one at a time makes the other wait.
      </p>
    </section>
  );
}

interface AnswerPanelProps {
  state: AnswerState | undefined;
  showKGInfo: boolean;
  /** Per source: whether the other answer used it too (undefined until both answers are in). */
  shared?: boolean[];
  onlyLabel: string;
  onlyClassName: string;
  spinnerClassName: string;
  onRetry: () => void;
}

function AnswerPanel({
  state,
  showKGInfo,
  shared,
  onlyLabel,
  onlyClassName,
  spinnerClassName,
  onRetry,
}: AnswerPanelProps) {
  if (!state || state.status === 'loading') {
    return (
      <div className="flex items-center justify-center h-32" role="status">
        <Loader2 className={`w-8 h-8 animate-spin ${spinnerClassName}`} aria-hidden="true" />
        <span className="sr-only">Generating answer</span>
      </div>
    );
  }
  if (state.status === 'error') {
    return <ErrorMessage title="Unable to get this answer." message={state.message} onRetry={onRetry} />;
  }
  return (
    <ComparisonResult
      answer={state}
      showKGInfo={showKGInfo}
      shared={shared}
      onlyLabel={onlyLabel}
      onlyClassName={onlyClassName}
    />
  );
}

// Comparison Result Component
interface ComparisonResultProps {
  answer: Answered;
  showKGInfo: boolean;
  shared?: boolean[];
  onlyLabel: string;
  onlyClassName: string;
}

/** Related concepts listed by name before "and N more". */
const RELATED_PREVIEW_COUNT = 8;

function ComparisonResult({
  answer,
  showKGInfo,
  shared,
  onlyLabel,
  onlyClassName,
}: ComparisonResultProps) {
  const { response, latencyMs } = answer;
  const related = response.related_concepts ?? [];
  const hiddenRelated = related.length - RELATED_PREVIEW_COUNT;
  const sources = response.sources ?? [];
  const sharedCount = shared?.filter(Boolean).length;

  return (
    <div className="space-y-4">
      {/* Answer */}
      <div>
        <h4 className="text-sm font-semibold text-gray-700 mb-2">Answer:</h4>
        <MarkdownContent className="text-sm">{response.answer}</MarkdownContent>
      </div>

      {/* KG Expansion Info */}
      {showKGInfo && response.expanded_concepts && response.expanded_concepts.length > 0 && (
        <div className="p-3 bg-green-50 border border-green-200 rounded-lg">
          <h4 className="text-sm font-semibold text-green-900 mb-2">
            Concepts used ({response.expanded_concepts.length}):
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {response.expanded_concepts.map((concept, idx) => (
              <span
                key={idx}
                className="inline-block px-2 py-1 bg-green-100 text-green-800 text-xs rounded-full"
              >
                {concept}
              </span>
            ))}
          </div>
          {related.length > 0 && (
            <p className="mt-2 text-xs text-green-800">
              {`Related in the graph, not searched: ${related.slice(0, RELATED_PREVIEW_COUNT).join(', ')}`}
              {hiddenRelated > 0 && ` and ${hiddenRelated} more`}
            </p>
          )}
        </div>
      )}

      {/* Sources, numbered as the answer cites them */}
      {sources.length > 0 && (
        <ComparisonSourceList
          sources={sources}
          shared={shared}
          onlyLabel={onlyLabel}
          onlyClassName={onlyClassName}
        />
      )}

      {/* Stats */}
      <dl className="grid grid-cols-2 sm:grid-cols-3 gap-4 pt-4 border-t border-gray-200">
        {sharedCount !== undefined && sources.length > 0 && (
          <div className="min-w-0">
            <dt className="text-xs text-gray-600">Shared sources</dt>
            <dd className="text-lg font-semibold text-gray-900">
              {`${sharedCount} of ${sources.length}`}
            </dd>
          </div>
        )}
        <div className="min-w-0">
          <dt className="text-xs text-gray-600">Answer time</dt>
          <dd className="text-lg font-semibold text-gray-900">{formatLatency(latencyMs)}</dd>
        </div>
        {response.model && (
          <div className="min-w-0">
            <dt className="text-xs text-gray-600">Model</dt>
            <dd className="break-words text-sm font-semibold text-gray-900">{response.model}</dd>
          </div>
        )}
      </dl>
    </div>
  );
}
