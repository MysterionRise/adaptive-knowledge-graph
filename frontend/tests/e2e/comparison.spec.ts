import { test, expect, plainRagAnswer, tutorAnswer, type ApiMock } from './fixtures';
import type { Locator, Page } from '@playwright/test';

const questionInput = (page: Page) =>
  page.getByLabel('Ask a question to compare both approaches:');
const compareButton = (page: Page) => page.getByRole('button', { name: 'Compare Approaches' });
// Matching titles for the two sides (#357)
const kgPanel = (page: Page) => page.getByRole('region', { name: 'KG expansion on' });
const plainPanel = (page: Page) => page.getByRole('region', { name: 'KG expansion off' });
const explainer = (page: Page) => page.getByRole('region', { name: 'How KG Expansion Works' });
const sourceList = (panel: Locator) => panel.getByRole('list', { name: 'Sources' });
const summary = (page: Page) => page.getByRole('region', { name: 'Source overlap' });

const CHAPTER = 'Westward Expansion and the Slavery Debate';
const source = (id: string, section: string) => ({
  id,
  text: `${section}: a passage on slavery and the territories after the Louisiana Purchase.`,
  module_title: `${CHAPTER} - ${section}`,
  chapter: CHAPTER,
  section,
  score: 0.03,
});

// Two retrievals that share four of their five passages (#358)
const missouri = source('m50110_2', 'The Missouri Crisis');
const purchase = source('m50094_5', 'Jefferson and the Louisiana Purchase');
const kansas = source('m50135_1', 'The Kansas-Nebraska Act');
const compromise = source('m50134_3', 'The Compromise of 1850');
const africanAmericans = source(
  'm50097_4',
  'African Americans in the New Republic and the Long Fight over Slavery in the Territories'
);
const freeport = source('m50136_6', 'The Lincoln-Douglas Debates and the Freeport Doctrine');

const overlapAnswers = {
  kg: {
    answer: 'The purchase reopened the slavery question [2], settled for a time in 1820 [1]; free Black Americans pressed against it [5].',
    sources: [missouri, purchase, kansas, compromise, africanAmericans],
  },
  plain: {
    answer: 'Expansion raised the question of slavery in the territories [1], and Douglas later answered it at Freeport [4].',
    sources: [missouri, purchase, kansas, freeport, compromise],
  },
};

/** Answer `POST /ask` with the two overlapping retrievals. */
function answerWithOverlap(api: ApiMock) {
  api.on('POST /ask', (request) => {
    const { question, use_kg_expansion: useKg } = request.postDataJSON();
    return {
      json: {
        question,
        ...(useKg ? overlapAnswers.kg : overlapAnswers.plain),
        expanded_concepts: useKg ? ['Louisiana Purchase', 'Slavery'] : null,
        related_concepts: null,
        kg_expansion_status: useKg ? 'ok' : 'disabled',
        retrieved_count: 5,
        model: 'llama3.1:8b-instruct-q4_K_M',
        attribution: tutorAnswer.attribution,
      },
    };
  });
}

async function compareOverlap(page: Page, api: ApiMock) {
  answerWithOverlap(api);
  await questionInput(page).fill('How did the Louisiana Purchase affect the debate over slavery?');
  await compareButton(page).click();
  await expect(summary(page)).toBeVisible();
}

/** The page's scroll width: wider than the window when the page scrolls sideways. */
const pageWidth = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth);

/** The right edge of the furthest-reaching element in `region`. */
const rightEdge = (region: Locator) =>
  region.evaluate((element) =>
    Math.max(
      ...[element, ...element.querySelectorAll('*')].map((node) => node.getBoundingClientRect().right)
    )
  );

/** The text of each element in `region` whose content is wider than its own box. */
const overflowing = (region: Locator) =>
  region.evaluate((element) =>
    [...element.querySelectorAll('*')]
      // Screen-reader text sits in a 1 px box on purpose
      .filter((node) => node.clientWidth > 1 && node.scrollWidth > node.clientWidth + 1)
      .map((node) => node.textContent)
  );

test.describe('Comparison Page', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/comparison');
  });

  test('shows the comparison form', async ({ page }) => {
    await expect(page).toHaveTitle('KG Expansion On and Off | Adaptive Knowledge Graph');
    await expect(page.getByRole('heading', { level: 1, name: 'KG Expansion On and Off' })).toBeVisible();
    await expect(questionInput(page)).toHaveAttribute(
      'placeholder',
      'e.g., Why did colonists protest with the Boston Tea Party?'
    );
    // Compare is disabled until a question is entered
    await expect(compareButton(page)).toBeDisabled();
  });

  test('offers US History example questions', async ({ page }) => {
    for (const question of [
      'Why did colonists protest with the Boston Tea Party?',
      'Why was the Spanish-American War significant for U.S. foreign policy?',
      'What did Manifest Destiny mean and how did it shape westward expansion?',
    ]) {
      await expect(page.getByRole('button', { name: question })).toBeVisible();
    }
  });

  test('explains before the first question how to read the comparison (#357)', async ({ page }) => {
    await expect(explainer(page)).toBeVisible();
    await expect(explainer(page)).toContainText(
      'The two answers often cite the same passages; Demo Status shows how often KG expansion ' +
        'helped, made no difference or hurt.'
    );
    // No number on this page: the measured effect is on Demo Status, read from the report
    await expect(explainer(page)).not.toContainText(/\bmost\b|\d/i);

    await explainer(page).getByRole('link', { name: 'Demo Status' }).click();

    await expect(page).toHaveURL('/demo-status');
    await expect(page.getByRole('heading', { name: 'Latest Evaluation' })).toBeVisible();
  });

  test('fills the question from an example', async ({ page }) => {
    await page.getByRole('button', { name: 'Why did colonists protest with the Boston Tea Party?' }).click();

    await expect(questionInput(page)).toHaveValue('Why did colonists protest with the Boston Tea Party?');
    await expect(compareButton(page)).toBeEnabled();
  });

  test('enables the compare button when a question is typed', async ({ page }) => {
    await questionInput(page).fill('Why did the colonists boycott British goods?');

    await expect(compareButton(page)).toBeEnabled();
  });

  test('compares answers with and without KG expansion', async ({ page, api }) => {
    await questionInput(page).fill('What caused the American Revolution?');
    await compareButton(page).click();

    await expect(page.getByRole('heading', { name: 'KG expansion on', exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'KG expansion off', exact: true })).toBeVisible();
    // Answers are rendered as Markdown (the answer's list comes before the sources)
    await expect(kgPanel(page).locator('strong')).toHaveText('With prerequisite context:');
    await expect(kgPanel(page).getByRole('list').first().getByRole('listitem')).toHaveText(
      tutorAnswer.expanded_concepts
    );
    await expect(plainPanel(page).getByText(plainRagAnswer)).toBeVisible();
    await expect(kgPanel(page).getByText('Concepts used (2):')).toBeVisible();
    await expect(kgPanel(page).getByText('Related in the graph, not searched: Townshend Acts')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'How KG Expansion Works' })).toBeVisible();

    const payloads = api.calls('POST /ask').map((request) => request.postDataJSON());
    expect(payloads).toHaveLength(2);
    expect(payloads).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ use_kg_expansion: true, subject: 'us_history' }),
        expect.objectContaining({ use_kg_expansion: false, subject: 'us_history' }),
      ])
    );
  });

  test('shows the backend error in both columns when the comparison fails', async ({
    page,
    api,
  }) => {
    api.on('POST /ask', { status: 500, json: { detail: 'An internal error occurred' } });

    await questionInput(page).fill('What caused the American Revolution?');
    await compareButton(page).click();

    for (const panel of [kgPanel(page), plainPanel(page)]) {
      await expect(panel.getByRole('alert')).toContainText('Unable to get this answer.');
      await expect(panel.getByRole('alert')).toContainText('An internal error occurred');
    }
    // The explainer is about the comparison, not an answer, so it stays (#357)
    await expect(explainer(page)).toBeVisible();
  });

  test('keeps one answer when the other fails and retries the failed one', async ({ page, api }) => {
    let plainAttempts = 0;
    api.on('POST /ask', (request) => {
      const { question, use_kg_expansion: useKg } = request.postDataJSON();
      if (!useKg && ++plainAttempts === 1) {
        return { status: 503, json: { detail: 'LLM service temporarily unavailable' } };
      }
      return {
        json: {
          question,
          answer: useKg ? 'Answer with KG expansion.' : plainRagAnswer,
          sources: [],
          expanded_concepts: useKg ? tutorAnswer.expanded_concepts : null,
          retrieved_count: 5,
          model: tutorAnswer.model,
          attribution: tutorAnswer.attribution,
        },
      };
    });

    await questionInput(page).fill('What caused the American Revolution?');
    await compareButton(page).click();

    await expect(kgPanel(page).getByText('Answer with KG expansion.')).toBeVisible();
    await expect(plainPanel(page).getByRole('alert')).toContainText(
      'LLM service temporarily unavailable'
    );

    await plainPanel(page).getByRole('button', { name: 'Retry' }).click();

    await expect(plainPanel(page).getByText(plainRagAnswer)).toBeVisible();
    expect(api.calls('POST /ask')).toHaveLength(3);
  });

  test("lists both answers' sources and how far they overlap (#358)", async ({ page, api }) => {
    await compareOverlap(page, api);

    await expect(summary(page)).toContainText('4 of 5 passages shared');
    await expect(summary(page)).toContainText('1 only with KG · 1 only without KG');
    await expect(summary(page)).toContainText(/answers in [\d.]+ m?s with KG, [\d.]+ m?s without/);

    await expect(sourceList(kgPanel(page)).getByRole('listitem')).toHaveText([
      /^Source 1: \[1\] The Missouri Crisis Shared$/,
      /^Source 2: \[2\] Jefferson and the Louisiana Purchase Shared$/,
      /^Source 3: \[3\] The Kansas-Nebraska Act Shared$/,
      /^Source 4: \[4\] The Compromise of 1850 Shared$/,
      /^Source 5: \[5\] African Americans in the New Republic.* Only with KG$/,
    ]);
    await expect(sourceList(plainPanel(page)).getByRole('listitem')).toHaveText([
      /^Source 1: \[1\] The Missouri Crisis Shared$/,
      /^Source 2: \[2\] Jefferson and the Louisiana Purchase Shared$/,
      /^Source 3: \[3\] The Kansas-Nebraska Act Shared$/,
      /^Source 4: \[4\] The Lincoln-Douglas Debates and the Freeport Doctrine Only without KG$/,
      /^Source 5: \[5\] The Compromise of 1850 Shared$/,
    ]);

    // Each [n] in an answer is the n-th source on its side
    for (const [panel, { answer, sources }] of [
      [kgPanel(page), overlapAnswers.kg],
      [plainPanel(page), overlapAnswers.plain],
    ] as const) {
      const cited = [...answer.matchAll(/\[(\d+)\]/g)].map((match) => Number(match[1]));
      expect(cited.length).toBeGreaterThan(1);
      for (const n of cited) {
        await expect(sourceList(panel).getByRole('listitem').nth(n - 1)).toContainText(
          `[${n}] ${sources[n - 1].section}`
        );
      }
    }

    for (const panel of [kgPanel(page), plainPanel(page)]) {
      await expect(panel.getByRole('definition').first()).toHaveText('4 of 5');
      await expect(panel.getByText('llama3.1:8b-instruct-q4_K_M')).toBeVisible();
    }
  });

  test('styles both answers alike (#357)', async ({ page, api }) => {
    await compareOverlap(page, api);

    /** The colours and border of a card and of its title bar. */
    const look = (panel: Locator) =>
      panel.evaluate((card) => {
        const style = (element: Element) => {
          const { backgroundColor, borderColor, borderWidth, color } = getComputedStyle(element);
          return { backgroundColor, borderColor, borderWidth, color };
        };
        const title = card.querySelector('h3') as Element;
        return {
          card: style(card),
          bar: style(title.parentElement as Element),
          title: style(title),
          icons: title.parentElement?.querySelectorAll('svg').length,
        };
      });
    expect(await look(kgPanel(page))).toEqual(await look(plainPanel(page)));

    const mark = (panel: Locator, label: string) =>
      sourceList(panel)
        .getByText(label, { exact: true })
        .evaluate((element) => getComputedStyle(element).backgroundColor);
    expect(await mark(kgPanel(page), 'Only with KG')).toBe(
      await mark(plainPanel(page), 'Only without KG')
    );
  });

  test('opens a source from the keyboard', async ({ page, api }) => {
    await compareOverlap(page, api);
    const [first, second] = [
      sourceList(kgPanel(page)).getByRole('button').nth(0),
      sourceList(kgPanel(page)).getByRole('button').nth(1),
    ];

    // The first source follows the Compare button in the tab order
    await compareButton(page).focus();
    await page.keyboard.press('Tab');
    await expect(first).toBeFocused();
    await expect(first).toHaveAccessibleName('Source 1: The Missouri Crisis Shared');
    // A visible focus ring
    expect(await first.evaluate((element) => getComputedStyle(element).boxShadow)).not.toBe('none');

    await page.keyboard.press('Enter');
    await expect(first).toHaveAttribute('aria-expanded', 'true');
    const panel = page.locator(`[id="${await first.getAttribute('aria-controls')}"]`);
    await expect(panel).toBeVisible();
    await expect(panel).toContainText(CHAPTER);
    await expect(panel).toContainText(missouri.text);

    await page.keyboard.press('Tab');
    await expect(second).toBeFocused();
    await page.keyboard.press('Space');
    await expect(second).toHaveAttribute('aria-expanded', 'true');
    await expect(first).toHaveAttribute('aria-expanded', 'false');
    await expect(panel).toBeHidden();

    await page.keyboard.press('Enter');
    await expect(second).toHaveAttribute('aria-expanded', 'false');
  });

  test('stacks the answers at phone width without widening the page', async ({ page, api }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await compareOverlap(page, api);
    // The longest source title, opened
    await sourceList(kgPanel(page)).getByRole('button').nth(4).click();

    const kg = (await kgPanel(page).boundingBox())!;
    const plain = (await plainPanel(page).boundingBox())!;
    expect(plain.x).toBe(kg.x);
    expect(plain.y).toBeGreaterThanOrEqual(kg.y + kg.height);
    // The page does not scroll sideways
    expect(await pageWidth(page)).toBe(375);
    // Nothing in the page's own content reaches past the window
    expect(await rightEdge(page.locator('#main-content'))).toBeLessThanOrEqual(375);
    // Nor may a source's title or text run past its own box, where the card would cut it off
    for (const panel of [kgPanel(page), plainPanel(page)]) {
      expect(await overflowing(sourceList(panel))).toEqual([]);
    }
  });

  test('shows the answers side by side on a wide screen', async ({ page, api }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await compareOverlap(page, api);
    await sourceList(plainPanel(page)).getByRole('button').nth(3).click();

    const kg = (await kgPanel(page).boundingBox())!;
    const plain = (await plainPanel(page).boundingBox())!;
    expect(plain.y).toBe(kg.y);
    expect(plain.x).toBeGreaterThan(kg.x + kg.width);
    expect(await pageWidth(page)).toBe(1280);
  });
});
