import { test, expect, tutorAnswer, tutorStream } from './fixtures';
import type { Page } from '@playwright/test';

const answerText = tutorAnswer.tokens.join('').trim();

/** An answer taller than the message log at any viewport: 14 paragraphs and 5 sources. */
const longAnswer = {
  ...tutorAnswer,
  sources: Array.from({ length: 5 }, (_, index) => ({
    ...tutorAnswer.sources[index % tutorAnswer.sources.length],
    module_title: `Imperial Reforms and Colonial Protests, 1763-1774 - Section ${index + 1}`,
    section: `Section ${index + 1}`,
  })),
  tokens: Array.from(
    { length: 14 },
    (_, index) =>
      `Paragraph ${index + 1}: Parliament pressed new taxes on the colonies, and colonial ` +
      'protest grew into organised resistance and, in the end, a war for independence.\n\n'
  ),
};

const questionInput = (page: Page) => page.getByRole('textbox', { name: 'Your question' });
const kgToggle = (page: Page) => page.getByRole('checkbox', { name: 'KG Expansion' });

test.describe('Chat Page', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/chat');
  });

  test('shows the chat interface', async ({ page }) => {
    await expect(page).toHaveTitle('AI Tutor | Adaptive Knowledge Graph');
    await expect(page.getByRole('heading', { name: 'AI Tutor Chat' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toBeVisible();
    await expect(questionInput(page)).toHaveAttribute('placeholder', 'Ask a question...');
    await expect(page.getByRole('button', { name: 'Send' })).toBeDisabled();
    await expect(page.getByRole('log', { name: 'Conversation' })).toHaveAttribute(
      'aria-live',
      'polite'
    );
  });

  test('shows US History example questions', async ({ page }) => {
    for (const question of [
      'Why was the Spanish-American War significant for U.S. foreign policy?',
      'Why did colonists protest with the Boston Tea Party?',
      'What was the Harlem Renaissance and why was it important?',
      'What did Manifest Destiny mean and how did it shape westward expansion?',
    ]) {
      await expect(page.getByRole('button', { name: question })).toBeVisible();
    }
  });

  test('streams an answer with KG expansion details and sources', async ({ page, api }) => {
    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByText('What caused the American Revolution?', { exact: true })).toBeVisible();
    await expect(page.getByText(answerText)).toBeVisible();
    await expect(page.getByRole('list', { name: 'Used for retrieval (2)' }).getByRole('listitem')).toHaveText(
      tutorAnswer.expanded_concepts
    );
    await expect(page.getByRole('list', { name: /^Related in the graph \(1\)/ }).getByRole('listitem')).toHaveText(
      tutorAnswer.related_concepts
    );
    await expect(page.getByText(tutorAnswer.attribution)).toBeVisible();
    await expect(page.getByText(`Model: ${tutorAnswer.model}`)).toBeVisible();
    await expect(page.getByText('KG expansion: ok')).toBeVisible();
    await expect(page.getByText(`${tutorAnswer.sources.length} chunks retrieved`)).toBeVisible();
    await expect(page.getByText('4 after window expansion')).toBeVisible();
    await expect(page.getByRole('log')).toHaveAttribute('aria-busy', 'false');

    const firstSource = page.getByRole('button', { name: /^Source 1/ });
    await expect(firstSource).toHaveAttribute('aria-expanded', 'false');
    await firstSource.click();
    await expect(firstSource).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByText(tutorAnswer.sources[0].text)).toBeVisible();
    await expect(page.getByText(tutorAnswer.sources[0].section)).toBeVisible();
    await expect(page.getByText(tutorAnswer.sources[1].section)).toBeVisible();

    const [request] = api.calls('POST /ask/stream');
    expect(request.postDataJSON()).toEqual({
      question: 'What caused the American Revolution?',
      use_kg_expansion: true,
      top_k: 5,
      subject: 'us_history',
    });
  });

  test('shows the thinking indicator until the answer starts', async ({ page, api }) => {
    let release!: () => void;
    const answerReady = new Promise<void>((resolve) => {
      release = resolve;
    });
    api.on('POST /ask/stream', async () => {
      await answerReady;
      return { body: tutorStream(), contentType: 'text/event-stream' };
    });

    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByText('Thinking...')).toBeVisible();
    await expect(questionInput(page)).toBeDisabled();
    await expect(page.getByRole('log')).toHaveAttribute('aria-busy', 'true');

    release();

    await expect(page.getByText(answerText)).toBeVisible();
    await expect(page.getByText('Thinking...')).toBeHidden();
    await expect(questionInput(page)).toBeEnabled();
  });

  test('asks an example question', async ({ page, api }) => {
    await page.getByRole('button', { name: 'Why did colonists protest with the Boston Tea Party?' }).click();

    await expect(
      page.getByText('Why did colonists protest with the Boston Tea Party?', { exact: true })
    ).toBeVisible();
    await expect(page.getByText(answerText)).toBeVisible();
    expect(api.calls('POST /ask/stream')[0].postDataJSON().question).toBe(
      'Why did colonists protest with the Boston Tea Party?'
    );
  });

  test('toggles KG expansion and sends the setting with the question', async ({ page, api }) => {
    await expect(kgToggle(page)).toBeChecked();
    // The label (with its text) wraps the visually hidden checkbox
    await page.getByText('KG Expansion', { exact: true }).click();
    await expect(kgToggle(page)).not.toBeChecked();

    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText(answerText)).toBeVisible();
    expect(api.calls('POST /ask/stream')[0].postDataJSON().use_kg_expansion).toBe(false);

    await page.getByText('KG Expansion', { exact: true }).click();
    await expect(kgToggle(page)).toBeChecked();
  });

  test('shows the error of an unavailable tutor and retries', async ({ page, api }) => {
    api.on('POST /ask/stream', {
      status: 503,
      json: { detail: 'LLM service temporarily unavailable' },
    });

    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByRole('main').getByRole('alert')).toContainText(
      'Sorry, I encountered an error: LLM service temporarily unavailable.'
    );

    api.on('POST /ask/stream', () => ({ body: tutorStream(), contentType: 'text/event-stream' }));
    await page.getByRole('button', { name: 'Retry' }).click();

    await expect(page.getByText(answerText)).toBeVisible();
    await expect(page.getByRole('main').getByRole('alert')).toHaveCount(0);
    expect(api.calls('POST /ask/stream')).toHaveLength(2);
  });

  test('shows an error reported while streaming', async ({ page, api }) => {
    const body = [
      `data: ${JSON.stringify({ type: 'metadata', sources: [], expanded_concepts: null })}\n\n`,
      `data: ${JSON.stringify({ type: 'error', content: 'The model returned an empty answer' })}\n\n`,
      'data: [DONE]\n\n',
    ].join('');
    api.on('POST /ask/stream', { body, contentType: 'text/event-stream' });

    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();

    await expect(page.getByRole('main').getByRole('alert')).toContainText(
      'Sorry, I encountered an error: The model returned an empty answer.'
    );
  });

  test('highlights the used and related concepts on the graph', async ({ page }) => {
    await questionInput(page).fill('What caused the American Revolution?');
    await page.getByRole('button', { name: 'Send' }).click();
    await expect(page.getByText(answerText)).toBeVisible();

    await page.getByRole('button', { name: 'View on Graph' }).click();

    await expect(page).toHaveURL('/graph');
    await expect(page.getByText(/Highlighting 3 concepts/)).toBeVisible();
  });

  // #341: a long answer used to scroll the whole window to a blank page
  for (const viewport of [
    { width: 1280, height: 800 },
    { width: 375, height: 667 },
  ]) {
    test(`only the message log scrolls after a long answer at ${viewport.width}x${viewport.height}`, async ({
      page,
      api,
    }) => {
      await page.setViewportSize(viewport);
      api.on('POST /ask/stream', {
        body: tutorStream(longAnswer),
        contentType: 'text/event-stream',
      });

      await questionInput(page).fill('What caused the American Revolution?');
      await page.getByRole('button', { name: 'Send' }).click();
      const log = page.getByRole('log', { name: 'Conversation' });
      await expect(log.getByText(/^Paragraph 14:/)).toBeVisible();
      await expect(log.getByRole('list', { name: 'Sources' }).getByRole('listitem')).toHaveCount(5);
      await expect(log).toHaveAttribute('aria-busy', 'false');

      // The window stays put and the document is no taller than the viewport
      expect(await page.evaluate(() => window.scrollY)).toBe(0);
      expect(await page.evaluate(() => document.scrollingElement?.scrollHeight)).toBe(
        viewport.height
      );
      // The log itself is scrolled to the end of the answer, and the input stays on screen
      await expect
        .poll(() => log.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight))
        .toBeLessThanOrEqual(1);
      await expect(questionInput(page)).toBeInViewport();

      // A follow-up typed straight after the answer is sent (the 30-minute demo's second step)
      await questionInput(page).fill('What was the Stamp Act?');
      await page.getByRole('button', { name: 'Send' }).click();
      await expect.poll(() => api.calls('POST /ask/stream').length).toBe(2);
      expect(api.calls('POST /ask/stream')[1].postDataJSON().question).toBe(
        'What was the Stamp Act?'
      );
    });
  }
});

test.describe('Chat Page with a question in the URL', () => {
  test('asks the question on load', async ({ page, api }) => {
    await page.goto('/chat?question=Explain%20the%20Constitution');

    await expect(page.getByText('Explain the Constitution', { exact: true })).toBeVisible();
    await expect(page.getByText(answerText)).toBeVisible();
    expect(api.calls('POST /ask/stream')).toHaveLength(1);
    expect(api.calls('POST /ask/stream')[0].postDataJSON().question).toBe(
      'Explain the Constitution'
    );
  });
});
