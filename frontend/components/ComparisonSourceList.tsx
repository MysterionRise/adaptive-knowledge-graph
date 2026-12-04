import { useId, useState } from 'react';
import type { Source } from '@/lib/types';

// The Chat page's source chips (`SourceList` in app/chat/page.tsx) behave the same way: one
// source open at a time, its chapter and text below it, "Show full text" for long previews.

const SOURCE_PREVIEW_LENGTH = 240;

const sourceTitle = (source: Source) => source.section ?? source.module_title ?? 'Source';

interface ComparisonSourceListProps {
  sources: Source[];
  /**
   * Per source, in order: whether the other answer used it too. Without it (the other answer
   * is still loading or failed) the sources carry no mark.
   */
  shared?: boolean[];
  /** The mark of a source only this answer used, e.g. "Only with KG". */
  onlyLabel: string;
  /** Classes of that mark (literal strings, so Tailwind generates them). */
  onlyClassName: string;
}

/**
 * An answer's sources, numbered as the answer cites them: `[n]` is the n-th source, the
 * order in which the prompt listed the passages. Each source can be opened to read it.
 */
export default function ComparisonSourceList({
  sources,
  shared,
  onlyLabel,
  onlyClassName,
}: ComparisonSourceListProps) {
  const id = useId();
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [showFull, setShowFull] = useState(false);
  const panelId = (index: number) => `${id}-source-${index}`;

  const toggle = (index: number) => {
    setOpenIndex((current) => (current === index ? null : index));
    setShowFull(false);
  };

  return (
    <div>
      <h4 id={`${id}-heading`} className="mb-2 text-sm font-semibold text-gray-700">
        Sources
      </h4>
      <ol aria-labelledby={`${id}-heading`} className="space-y-1.5">
        {sources.map((source, index) => {
          const isOpen = openIndex === index;
          const isShared = shared?.[index];
          const isLong = source.text.length > SOURCE_PREVIEW_LENGTH;
          const text =
            isLong && !showFull
              ? `${source.text.slice(0, SOURCE_PREVIEW_LENGTH).trimEnd()}…`
              : source.text;

          return (
            <li key={index}>
              <button
                type="button"
                onClick={() => toggle(index)}
                aria-expanded={isOpen}
                aria-controls={panelId(index)}
                className={`flex w-full items-start gap-2 rounded-md border px-2 py-1.5 text-left text-xs transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500 ${
                  isOpen
                    ? 'border-primary-300 bg-primary-50 text-primary-900'
                    : 'border-gray-200 bg-white text-gray-700 hover:border-gray-300 hover:bg-gray-50'
                }`}
              >
                <span className="sr-only">{`Source ${index + 1}: `}</span>
                <span aria-hidden="true" className="shrink-0 font-mono text-gray-500">
                  {`[${index + 1}]`}
                </span>{' '}
                <span className="min-w-0 flex-1 break-words">{sourceTitle(source)}</span>
                {isShared !== undefined && (
                  <>
                    {' '}
                    <span
                      className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ${
                        isShared ? 'border-gray-200 bg-gray-50 text-gray-600' : onlyClassName
                      }`}
                    >
                      {isShared ? 'Shared' : onlyLabel}
                    </span>
                  </>
                )}
              </button>

              {isOpen && (
                <div
                  id={panelId(index)}
                  className="mt-1.5 rounded-lg border border-gray-200 bg-gray-50 p-3 text-sm"
                >
                  {source.chapter && (
                    <div className="mb-2 text-xs font-medium text-gray-600">{source.chapter}</div>
                  )}
                  <p className="break-words text-gray-700">{text}</p>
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
            </li>
          );
        })}
      </ol>
    </div>
  );
}
