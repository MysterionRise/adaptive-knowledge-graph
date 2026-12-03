import { readFileSync } from 'fs';
import { join } from 'path';
import {
  CHAT_EXAMPLES,
  COMPARISON_EXAMPLES,
  FALLBACK_EXAMPLE_SUBJECT,
  examplesFor,
} from '@/lib/examples';

const REPO_ROOT = join(__dirname, '..', '..', '..');

/** The question #340 tracks: retrieval misses its passages, so no page may offer it. */
const TRACKED_FAILURE = 'What caused the American Revolution?';

/** The subject IDs of `config/subjects.yaml` (the keys under `subjects:`). */
function configuredSubjects(): string[] {
  const text = readFileSync(join(REPO_ROOT, 'config', 'subjects.yaml'), 'utf8');
  const body = text.slice(text.search(/^subjects:\s*$/m));
  return Array.from(body.matchAll(/^ {2}([a-z0-9_]+):\s*$/gm), (match) => match[1]);
}

interface GoldenCase {
  id: string;
  subject: string;
  question: string;
  split: string;
}

/** The cases of `data/evals/golden_qa.yaml` (every case quotes its question). */
function goldenCases(): GoldenCase[] {
  const text = readFileSync(join(REPO_ROOT, 'data', 'evals', 'golden_qa.yaml'), 'utf8');
  return text
    .split(/^ {2}- id: /m)
    .slice(1)
    .map((block) => ({
      id: block.split('\n', 1)[0].trim(),
      subject: /^ {4}subject: (\S+)$/m.exec(block)?.[1] ?? '',
      question: JSON.parse(/^ {4}question: (".*")$/m.exec(block)?.[1] ?? '""') as string,
      split: /^ {4}split: (\S+)$/m.exec(block)?.[1] ?? '',
    }));
}

const PAGES = [
  ['chat', CHAT_EXAMPLES, 4],
  ['comparison', COMPARISON_EXAMPLES, 3],
] as const;

describe('example questions', () => {
  it('reads the subjects and golden cases it checks against', () => {
    expect(configuredSubjects()).toEqual(
      expect.arrayContaining(['us_history', 'economics'])
    );
    expect(goldenCases().length).toBeGreaterThan(20);
  });

  describe.each(PAGES)('the %s page', (page, lists, size) => {
    it('has a list for every subject in config/subjects.yaml', () => {
      expect(Object.keys(lists).sort()).toEqual(configuredSubjects().sort());
    });

    it(`offers ${size} distinct questions per subject`, () => {
      for (const questions of Object.values(lists)) {
        expect(questions).toHaveLength(size);
        expect(new Set(questions).size).toBe(size);
      }
    });

    it('does not offer the tracked failure of #340', () => {
      for (const questions of Object.values(lists)) {
        expect(questions).not.toContain(TRACKED_FAILURE);
      }
    });

    it('offers only US History questions from the rehearsal split of the golden set', () => {
      const rehearsal = goldenCases().filter(
        (golden) => golden.subject === 'us_history' && golden.split === 'rehearsal'
      );
      for (const question of lists.us_history) {
        expect(rehearsal.map((golden) => golden.question)).toContain(question);
      }
    });

    it('falls back to the US History list for a subject without one', () => {
      expect(examplesFor(page, 'chemistry')).toBe(lists[FALLBACK_EXAMPLE_SUBJECT]);
      // Only a subject's own key counts, not one inherited from Object.prototype
      expect(examplesFor(page, 'constructor')).toBe(lists[FALLBACK_EXAMPLE_SUBJECT]);
      expect(examplesFor(page, 'economics')).toBe(lists.economics);
    });
  });

  it('keeps the tracked failure in the golden set', () => {
    expect(goldenCases()).toContainEqual(
      expect.objectContaining({ id: 'us_history_revolution_causes', question: TRACKED_FAILURE })
    );
  });

  it('offers the US History starters that answered in every committed run (#340)', () => {
    expect(CHAT_EXAMPLES.us_history).toEqual([
      'Why was the Spanish-American War significant for U.S. foreign policy?',
      'Why did colonists protest with the Boston Tea Party?',
      'What was the Harlem Renaissance and why was it important?',
      'What did Manifest Destiny mean and how did it shape westward expansion?',
    ]);
    // The Harlem Renaissance question is left out: its KG expansion is empty
    expect(COMPARISON_EXAMPLES.us_history).toEqual([
      'Why did colonists protest with the Boston Tea Party?',
      'Why was the Spanish-American War significant for U.S. foreign policy?',
      'What did Manifest Destiny mean and how did it shape westward expansion?',
    ]);
  });

  it('keeps the Economics examples', () => {
    expect(CHAT_EXAMPLES.economics).toEqual([
      'How do supply and demand determine prices?',
      'What is the role of the Federal Reserve?',
      'Explain the causes of inflation',
      'What is comparative advantage in trade?',
    ]);
    expect(COMPARISON_EXAMPLES.economics).toEqual(CHAT_EXAMPLES.economics.slice(0, 3));
  });

  it('offers on the Compare page only questions that are chat starters too', () => {
    for (const [subject, questions] of Object.entries(COMPARISON_EXAMPLES)) {
      for (const question of questions) {
        expect(CHAT_EXAMPLES[subject]).toContain(question);
      }
    }
  });
});
