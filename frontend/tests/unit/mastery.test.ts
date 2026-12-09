import {
  INITIAL_MASTERY,
  MASTERED_ACCURACY,
  MASTERED_MIN_ATTEMPTS,
  MASTERY_BAND_LABELS,
  MASTERY_BAND_STYLES,
  MASTERY_IN_PROGRESS,
  MASTERY_MASTERED,
  evidenceLabel,
  isMasteryBand,
  masteryBand,
  masteryLevelOf,
  masteryRecordOf,
  storedMasteryOf,
  type ConceptMastery,
  type MasteryBand,
} from '@/lib/mastery';

const BANDS: MasteryBand[] = ['mastered', 'in_progress', 'to_learn'];

describe('masteryBand', () => {
  // The rule mastered-v1 of the API (`mastery_band` in backend/app/student/models.py), which
  // the interface applies to a record that came without the API's band. Until #350 the
  // interface called any level from 0.7 "Mastered", so two correct answers (0.3 -> 0.615 ->
  // 0.855) were enough.
  it.each<[number, number, number, MasteryBand]>([
    [0, 0, 0, 'to_learn'],
    [0.39, 0, 0, 'to_learn'],
    [0.4, 0, 0, 'in_progress'],
    [0.69, 5, 5, 'in_progress'],
    [0.7, 5, 4, 'mastered'],
    [0.99, 4, 4, 'in_progress'],
    [0.9, 10, 7, 'in_progress'],
    [0.9, 10, 8, 'mastered'],
    [1, 0, 0, 'in_progress'],
  ])('bands mastery %s, %s answers, %s correct, as %s', (level, attempts, correct, band) => {
    expect(masteryBand({ masteryLevel: level, attempts, correctAttempts: correct })).toBe(band);
  });

  it('does not call a fresh concept mastered after two correct answers', () => {
    // The API's records after two correct answers from the initial 0.3
    const twoCorrect = { masteryLevel: 0.855, attempts: 2, correctAttempts: 2 };

    expect(masteryBand(twoCorrect)).toBe('in_progress');
    expect(masteryBand({ ...twoCorrect, band: 'in_progress' })).toBe('in_progress');
  });

  it('never calls a level without answers mastered', () => {
    expect(masteryBand({ masteryLevel: 1 })).toBe('in_progress');
    expect(masteryBand({ masteryLevel: MASTERY_MASTERED })).toBe('in_progress');
  });

  it("uses the API's band when there is one", () => {
    expect(
      masteryBand({ masteryLevel: 0.95, attempts: 10, correctAttempts: 10, band: 'in_progress' })
    ).toBe('in_progress');
    expect(
      masteryBand({ masteryLevel: 0.72, attempts: 5, correctAttempts: 4, band: 'mastered' })
    ).toBe('mastered');
  });

  it('starts each band at the exported thresholds', () => {
    const [needed, outOf] = MASTERED_ACCURACY;
    const enough = { attempts: MASTERED_MIN_ATTEMPTS, correctAttempts: needed };

    expect([needed, outOf]).toEqual([4, 5]);
    expect(MASTERY_IN_PROGRESS).toBeLessThan(MASTERY_MASTERED);
    expect(masteryBand({ masteryLevel: MASTERY_IN_PROGRESS })).toBe('in_progress');
    expect(masteryBand({ masteryLevel: MASTERY_MASTERED, ...enough })).toBe('mastered');
    const tooFew = { attempts: MASTERED_MIN_ATTEMPTS - 1, correctAttempts: needed - 1 };
    expect(masteryBand({ masteryLevel: MASTERY_MASTERED, ...tooFew })).toBe('in_progress');
    expect(
      masteryBand({ masteryLevel: MASTERY_MASTERED, ...enough, correctAttempts: needed - 1 })
    ).toBe('in_progress');
  });
});

describe('isMasteryBand', () => {
  it.each(BANDS)('accepts %s', (band) => {
    expect(isMasteryBand(band)).toBe(true);
  });

  it.each([undefined, null, 'Mastered', 'expert', 1])('rejects %p', (value) => {
    expect(isMasteryBand(value)).toBe(false);
  });
});

describe('evidenceLabel', () => {
  it.each([
    [0, 0, 'No answers yet'],
    [1, 1, '1 answer, 1 correct'],
    [1, 0, '1 answer, 0 correct'],
    [3, 2, '3 answers, 2 correct'],
  ])('describes %s answers with %s correct as "%s"', (attempts, correctAttempts, label) => {
    expect(evidenceLabel({ attempts, correctAttempts })).toBe(label);
  });
});

describe('mastery records', () => {
  const tracked: ConceptMastery = {
    conceptName: 'Stamp Act',
    masteryLevel: 0.615,
    attempts: 1,
    correctAttempts: 1,
    band: 'in_progress',
    lastAssessed: null,
  };
  const map = { 'Stamp Act': tracked };

  it('returns the stored record or an initial one', () => {
    expect(storedMasteryOf(map, 'Stamp Act')).toBe(tracked);
    expect(masteryRecordOf(map, 'Stamp Act')).toBe(tracked);
    expect(storedMasteryOf(map, 'Tea Act')).toBeUndefined();
    expect(masteryRecordOf(map, 'Tea Act')).toEqual({
      conceptName: 'Tea Act',
      masteryLevel: INITIAL_MASTERY,
      attempts: 0,
      correctAttempts: 0,
      lastAssessed: null,
    });
    expect(masteryLevelOf(map, 'Tea Act')).toBe(INITIAL_MASTERY);
  });

  it('finds no record for a topic named after an object property', () => {
    expect(storedMasteryOf(map, 'constructor')).toBeUndefined();
    expect(masteryLevelOf(map, 'constructor')).toBe(INITIAL_MASTERY);
  });
});

describe('mastery band labels and styles', () => {
  it('labels every band', () => {
    expect(MASTERY_BAND_LABELS).toEqual({
      mastered: 'Mastered',
      in_progress: 'In Progress',
      to_learn: 'To Learn',
    });
  });

  it('colours mastered green, in progress blue and to learn gray', () => {
    expect(MASTERY_BAND_STYLES.mastered.bar).toBe('bg-emerald-500');
    expect(MASTERY_BAND_STYLES.in_progress.bar).toBe('bg-blue-500');
    expect(MASTERY_BAND_STYLES.to_learn.bar).toBe('bg-gray-300');
  });

  it.each(BANDS)('gives the %s band a bar, text, chip and stroke class', (band) => {
    const styles = MASTERY_BAND_STYLES[band];

    expect(styles.bar).toMatch(/^bg-[a-z]+-\d{3}$/);
    expect(styles.text).toMatch(/^text-[a-z]+-\d{3}$/);
    expect(styles.stroke).toMatch(/^stroke-[a-z]+-\d{3}$/);
    expect(styles.chip.split(' ')).toEqual([
      expect.stringMatching(/^text-/),
      expect.stringMatching(/^bg-/),
      expect.stringMatching(/^border-/),
    ]);
  });
});
