/**
 * Example questions per subject: the chat starters and the Compare examples.
 *
 * The US History questions are rehearsal cases of `data/evals/golden_qa.yaml` whose expected
 * section was retrieved in every committed evaluation run, and which got a cited answer in every
 * committed run that generated answers (#340). The old first starter, on the causes of the
 * American Revolution, is not offered: retrieval misses its 1763-1774 passages today, and it stays
 * in the golden set as the tracked failure `us_history_revolution_causes`.
 */

export type ExamplePage = 'chat' | 'comparison';

type ExampleLists = Readonly<Record<string, readonly string[]>>;

/** The subject whose examples a subject without its own list shows. */
export const FALLBACK_EXAMPLE_SUBJECT = 'us_history';

/** Chat starters, four per subject. */
export const CHAT_EXAMPLES: ExampleLists = {
  us_history: [
    'Why was the Spanish-American War significant for U.S. foreign policy?',
    'Why did colonists protest with the Boston Tea Party?',
    'What was the Harlem Renaissance and why was it important?',
    'What did Manifest Destiny mean and how did it shape westward expansion?',
  ],
  economics: [
    'How do supply and demand determine prices?',
    'What is the role of the Federal Reserve?',
    'Explain the causes of inflation',
    'What is comparative advantage in trade?',
  ],
  biology: [
    'What is the process of photosynthesis?',
    'How does DNA replication work?',
    'Explain natural selection and evolution',
    'What are the stages of cellular respiration?',
  ],
  world_history: [
    'What caused the fall of the Roman Empire?',
    'Explain the impact of the Renaissance',
    'How did colonialism shape the modern world?',
    'What were the causes of World War I?',
  ],
};

/**
 * Compare examples, three per subject. US History leaves out the Harlem Renaissance question: its
 * KG expansion was empty in every committed run, so both answers would be the same.
 */
export const COMPARISON_EXAMPLES: ExampleLists = {
  us_history: [
    'Why did colonists protest with the Boston Tea Party?',
    'Why was the Spanish-American War significant for U.S. foreign policy?',
    'What did Manifest Destiny mean and how did it shape westward expansion?',
  ],
  economics: [
    'How do supply and demand determine prices?',
    'What is the role of the Federal Reserve?',
    'Explain the causes of inflation',
  ],
  biology: [
    'What is the process of photosynthesis?',
    'How does DNA replication work?',
    'Explain natural selection and evolution',
  ],
  world_history: [
    'What caused the fall of the Roman Empire?',
    'Explain the impact of the Renaissance',
    'How did colonialism shape the modern world?',
  ],
};

const EXAMPLES: Readonly<Record<ExamplePage, ExampleLists>> = {
  chat: CHAT_EXAMPLES,
  comparison: COMPARISON_EXAMPLES,
};

/**
 * The example questions a page shows for a subject. A subject without a list gets the US History
 * list. Only a subject's own key counts, so an ID such as `constructor` falls back too.
 */
export function examplesFor(page: ExamplePage, subject: string): readonly string[] {
  const lists = EXAMPLES[page];
  return Object.prototype.hasOwnProperty.call(lists, subject)
    ? lists[subject]
    : lists[FALLBACK_EXAMPLE_SUBJECT];
}
