import type { Source } from '@/lib/types';

/**
 * What a comparison matches two answers' sources by: the chunk id. A source without one (a
 * window retrieval result, or a backend from before chunk ids were sent) falls back to its
 * section and text preview, which two different chunks are very unlikely to share.
 */
export function sourceKey(source: Source): string {
  return source.id ? `id:${source.id}` : `text:${source.section ?? ''}\n${source.text}`;
}

/** How the sources of the answers with and without KG expansion overlap. */
export interface SourceOverlap {
  /** Per KG source, in order: whether the answer without KG expansion has it too. */
  kgShared: boolean[];
  /** Per source of the answer without KG expansion, in order: whether the KG answer has it too. */
  plainShared: boolean[];
  /** Passages both answers used. */
  shared: number;
  /** Passages only the KG answer used. */
  onlyKg: number;
  /** Passages only the answer without KG expansion used. */
  onlyPlain: number;
}

export function sourceOverlap(kgSources: Source[], plainSources: Source[]): SourceOverlap {
  const kgKeys = kgSources.map(sourceKey);
  const plainKeys = plainSources.map(sourceKey);
  const kgSet = new Set(kgKeys);
  const plainSet = new Set(plainKeys);
  const kgShared = kgKeys.map((key) => plainSet.has(key));
  const plainShared = plainKeys.map((key) => kgSet.has(key));

  return {
    kgShared,
    plainShared,
    shared: [...kgSet].filter((key) => plainSet.has(key)).length,
    onlyKg: [...kgSet].filter((key) => !plainSet.has(key)).length,
    onlyPlain: [...plainSet].filter((key) => !kgSet.has(key)).length,
  };
}

/** "4 of 5 passages shared", or "3 passages shared (5 with KG, 3 without)" for unequal lists. */
export function sharedPassagesText(overlap: SourceOverlap, kgCount: number, plainCount: number) {
  const noun = (count: number) => (count === 1 ? 'passage' : 'passages');
  return kgCount === plainCount
    ? `${overlap.shared} of ${kgCount} ${noun(kgCount)} shared`
    : `${overlap.shared} ${noun(overlap.shared)} shared (${kgCount} with KG, ${plainCount} without)`;
}

/** A latency in milliseconds, e.g. "850 ms" or "6.1 s". */
export function formatLatency(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
