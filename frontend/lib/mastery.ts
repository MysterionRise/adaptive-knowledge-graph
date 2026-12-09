import type { Difficulty, MasteryBand } from './types';

export type { MasteryBand };

/** Mastery assumed for a concept the learner has not practised yet (same as the backend). */
export const INITIAL_MASTERY = 0.3;

export interface ConceptMastery {
  conceptName: string;
  masteryLevel: number; // 0.0 - 1.0
  /** Answers the API has recorded for the concept. */
  attempts: number;
  /** Correct answers among them. */
  correctAttempts: number;
  /** The band the API decided; absent when the API sent none. */
  band?: MasteryBand;
  lastAssessed: string | null;
}

/** A concept the learner has not practised yet. */
export function initialMastery(conceptName: string): ConceptMastery {
  return {
    conceptName,
    masteryLevel: INITIAL_MASTERY,
    attempts: 0,
    correctAttempts: 0,
    lastAssessed: null,
  };
}

/** The record of an assessed concept. Only a concept's own key counts: `constructor` has none. */
export function storedMasteryOf(
  masteryMap: Record<string, ConceptMastery>,
  concept: string
): ConceptMastery | undefined {
  const assessed = Object.prototype.hasOwnProperty.call(masteryMap, concept);
  return assessed ? masteryMap[concept] : undefined;
}

/** The mastery record of a concept, or an initial one when it has not been assessed yet. */
export function masteryRecordOf(
  masteryMap: Record<string, ConceptMastery>,
  concept: string
): ConceptMastery {
  return storedMasteryOf(masteryMap, concept) ?? initialMastery(concept);
}

/** Mastery of a concept, or the initial mastery when it has not been assessed yet. */
export function masteryLevelOf(masteryMap: Record<string, ConceptMastery>, concept: string): number {
  return masteryRecordOf(masteryMap, concept).masteryLevel;
}

/** Question difficulty the backend targets for a mastery level. */
export function targetDifficultyFor(mastery: number): Difficulty {
  if (mastery < 0.4) return 'easy';
  if (mastery <= 0.7) return 'medium';
  return 'hard';
}

// The band rule `mastered-v1` of the API (`mastery_band` in backend/app/student/models.py).
// The API decides the band; these constants only band a record that came without one.

/** Mastery level that "mastered" needs, besides the evidence below. */
export const MASTERY_MASTERED = 0.7;
/** Mastery from which a concept counts as in progress; below it, the concept is still to learn. */
export const MASTERY_IN_PROGRESS = 0.4;
/** Answers on a concept that "mastered" needs at least. */
export const MASTERED_MIN_ATTEMPTS = 5;
/** Share of correct answers that "mastered" needs at least: 4 of every 5 (80%). */
export const MASTERED_ACCURACY: readonly [needed: number, outOf: number] = [4, 5];

const MASTERY_BANDS: readonly unknown[] = [
  'mastered',
  'in_progress',
  'to_learn',
] satisfies MasteryBand[];

/** Whether a value from the API is a band name. */
export function isMasteryBand(value: unknown): value is MasteryBand {
  return MASTERY_BANDS.includes(value);
}

/** What a band rests on: the level, the answers behind it and the API's band, if any. */
export interface MasteryEvidence {
  masteryLevel: number;
  /** Answers on the concept; none when left out. */
  attempts?: number;
  correctAttempts?: number;
  band?: MasteryBand;
}

/**
 * The band of a concept: the one classification behind every mastery display.
 *
 * The band the API decided wins. Without one, the same rule applies here: "mastered" needs at
 * least 5 answers, at least 80% of them correct and a level of at least 0.7, so a level alone,
 * however high, is at most "in progress" (two correct answers from 0.3 reach 0.85).
 */
export function masteryBand({
  masteryLevel,
  attempts = 0,
  correctAttempts = 0,
  band,
}: MasteryEvidence): MasteryBand {
  if (band !== undefined) return band;
  const [needed, outOf] = MASTERED_ACCURACY;
  if (
    attempts >= MASTERED_MIN_ATTEMPTS &&
    outOf * correctAttempts >= needed * attempts &&
    masteryLevel >= MASTERY_MASTERED
  ) {
    return 'mastered';
  }
  if (masteryLevel >= MASTERY_IN_PROGRESS) return 'in_progress';
  return 'to_learn';
}

/** The answers a mastery estimate rests on, e.g. "3 answers, 2 correct". */
export function evidenceLabel({
  attempts,
  correctAttempts,
}: Pick<ConceptMastery, 'attempts' | 'correctAttempts'>): string {
  if (attempts === 0) return 'No answers yet';
  return `${attempts} ${attempts === 1 ? 'answer' : 'answers'}, ${correctAttempts} correct`;
}

export const MASTERY_BAND_LABELS: Record<MasteryBand, string> = {
  mastered: 'Mastered',
  in_progress: 'In Progress',
  to_learn: 'To Learn',
};

/**
 * Tailwind classes of each band: a progress bar, a percentage, a card ("chip") and an SVG
 * progress ring. Full literals, so Tailwind's content scanner picks them up.
 */
export const MASTERY_BAND_STYLES: Record<
  MasteryBand,
  { bar: string; text: string; chip: string; stroke: string }
> = {
  mastered: {
    bar: 'bg-emerald-500',
    text: 'text-emerald-600',
    chip: 'text-emerald-600 bg-emerald-50 border-emerald-200',
    stroke: 'stroke-emerald-500',
  },
  in_progress: {
    bar: 'bg-blue-500',
    text: 'text-blue-600',
    chip: 'text-blue-600 bg-blue-50 border-blue-200',
    stroke: 'stroke-blue-500',
  },
  to_learn: {
    bar: 'bg-gray-300',
    text: 'text-gray-400',
    chip: 'text-gray-400 bg-gray-50 border-gray-200',
    stroke: 'stroke-gray-300',
  },
};
