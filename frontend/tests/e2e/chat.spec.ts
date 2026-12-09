import { test, expect, expectNoSidewaysScroll, tutorAnswer, tutorStream } from './fixtures';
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
/** Shown under the question box: the request carries the question alone (#356). */
const standsAlone =
  'Each question is answered on its own; earlier messages are not sent. Name the topic in each question.';

test.describe('Chat Page', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/chat');
  });

  test('shows the chat interface', async ({ page }) => {
    await expect(page).toHaveTitle('AI Tutor | Adaptive Knowledge Graph');
    await expect(page.getByRole('heading', { name: 'AI Tutor Chat' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toBeVisible();
    await expect(questionInput(page)).toHaveAttribute('placeholder', 'Ask a question...');
    // Before the first question: each question is answered on its own (#356)
    await expect(page.getByText(standsAlone)).toBeVisible();
    await expect(questionInput(page)).toHaveAccessibleDescription(standsAlone);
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
      await expect(page.getByText(standsAlone)).toBeInViewport();

      // A second question typed straight after the answer is sent, alone, as the hint says
      // (the 30-minute demo's second step, a second question from the same chapter: #356)
      await questionInput(page).fill('What was the Stamp Act?');
      await page.getByRole('button', { name: 'Send' }).click();
      await expect.poll(() => api.calls('POST /ask/stream').length).toBe(2);
      expect(api.calls('POST /ask/stream')[1].postDataJSON()).toEqual({
        question: 'What was the Stamp Act?',
        use_kg_expansion: true,
        top_k: 5,
        subject: 'us_history',
      });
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

  // #373 (C061): the conversation is kept in the tab (#355), so a question left in the URL
  // would be asked again, and added again, on every reload and every Back to the page
  test('asks it once: a reload, or View on Graph and Back, asks nothing again', async ({
    page,
    api,
  }) => {
    const log = page.getByRole('log', { name: 'Conversation' });
    const question = log.getByText('Explain the Constitution', { exact: true });
    // A question in the URL is asked in a task after the page has rendered: give it the time
    const letPendingTasksRun = () =>
      page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 250)));

    await page.goto('/chat?question=Explain%20the%20Constitution');
    await expect(log.getByText(answerText)).toBeVisible();
    // Taken out of the URL once it is asked
    await expect(page).toHaveURL('/chat');

    await page.reload();
    await expect(log.getByText(answerText)).toBeVisible();
    await letPendingTasksRun();
    await expect(question).toHaveCount(1);
    expect(api.calls('POST /ask/stream')).toHaveLength(1);

    await log.getByRole('button', { name: 'View on Graph' }).click();
    await expect(page).toHaveURL('/graph');
    await page.goBack();
    await expect(page).toHaveURL('/chat');
    await expect(log.getByText(answerText)).toBeVisible();
    await letPendingTasksRun();
    await expect(question).toHaveCount(1);
    await expect(log.getByText(answerText)).toHaveCount(1);
    expect(api.calls('POST /ask/stream')).toHaveLength(1);
  });

  test('keeps streaming the answer while the question leaves the URL', async ({ page, api }) => {
    let sendAnswer = () => {};
    const answerSent = new Promise<void>((resolve) => {
      sendAnswer = resolve;
    });
    api.on('POST /ask/stream', async () => {
      await answerSent;
      return { body: tutorStream(), contentType: 'text/event-stream' };
    });

    await page.goto('/chat?question=Explain%20the%20Constitution');
    await expect(page.getByText('Thinking...')).toBeVisible();
    await expect(page).toHaveURL('/chat');
    sendAnswer();

    const log = page.getByRole('log', { name: 'Conversation' });
    await expect(log.getByText(answerText)).toBeVisible();
    await expect(log.getByText('This answer was interrupted before it finished.')).toHaveCount(0);
    expect(api.calls('POST /ask/stream')).toHaveLength(1);
  });
});

// #355: the conversation is kept in the tab (sessionStorage) across navigation and reloads
test.describe('Chat conversation across navigation and reloads', () => {
  const firstQuestion = 'Why did colonists oppose the Townshend Acts?';
  const secondQuestion = 'What was the Stamp Act?';
  const interrupted = 'This answer was interrupted before it finished.';

  const conversationLog = (page: Page) => page.getByRole('log', { name: 'Conversation' });

  async function askQuestion(page: Page, question: string) {
    await questionInput(page).fill(question);
    await page.getByRole('button', { name: 'Send' }).click();
  }

  /**
   * Hydration errors: the production build reports a mismatch as an uncaught error (React
   * error #418), a development build logs it to the console.
   */
  function watchHydrationErrors(page: Page): string[] {
    const messages: string[] = [];
    const record = (text: string) => {
      if (/hydrat|react\.dev\/errors\/(418|423|425)\b/i.test(text)) messages.push(text);
    };
    page.on('pageerror', (error) => record(error.message));
    page.on('console', (message) => {
      if (['error', 'warning'].includes(message.type())) record(message.text());
    });
    return messages;
  }

  /**
   * From the next page load on, records whether the welcome screen was in the page after any
   * DOM update. Returns a function that reads the record.
   */
  async function watchWelcomeScreen(page: Page) {
    await page.addInitScript(() => {
      const record = () => {
        if (document.body?.textContent?.includes('Welcome to the AI Tutor!')) {
          (window as unknown as { welcomeShown: boolean }).welcomeShown = true;
        }
      };
      new MutationObserver(record).observe(document, { childList: true, subtree: true });
    });
    return () =>
      page.evaluate(() => (window as unknown as { welcomeShown?: boolean }).welcomeShown ?? false);
  }

  /**
   * From the next page load on, counts the updates that add elements straight into a
   * conversation log, which is a live region where additions are announced. Returns a
   * function that reads the count.
   */
  async function watchLogAdditions(page: Page) {
    await page.addInitScript(() => {
      const watch = { additions: 0 };
      (window as unknown as { logWatch: typeof watch }).logWatch = watch;
      new MutationObserver((records) => {
        for (const record of records) {
          const intoLog =
            record.target instanceof Element && record.target.matches('[role="log"]');
          if (intoLog && Array.from(record.addedNodes).some((node) => node instanceof Element)) {
            watch.additions += 1;
          }
        }
      }).observe(document, { childList: true, subtree: true });
    });
    return () =>
      page.evaluate(
        () => (window as unknown as { logWatch: { additions: number } }).logWatch.additions
      );
  }

  const savedConversation = (page: Page) =>
    page.evaluate(() => JSON.parse(sessionStorage.getItem('akg-chat') ?? 'null'));

  const returnPaths: Array<{ name: string; leaveAndReturn: (page: Page) => Promise<void> }> = [
    {
      name: 'View on Graph and Back',
      leaveAndReturn: async (page) => {
        await page.getByRole('button', { name: 'View on Graph' }).last().click();
        await expect(page).toHaveURL('/graph');
        await expect(page.getByText(/Highlighting 3 concepts/)).toBeVisible();
        await page.goBack();
      },
    },
    {
      name: 'a reload',
      leaveAndReturn: async (page) => {
        await page.reload();
      },
    },
    {
      name: 'a nav-link round trip',
      leaveAndReturn: async (page) => {
        const nav = page.getByRole('navigation', { name: 'Main' });
        await nav.getByRole('link', { name: 'Graph', exact: true }).click();
        await expect(page).toHaveURL('/graph');
        await nav.getByRole('link', { name: 'AI Tutor', exact: true }).click();
      },
    },
  ];

  for (const { name, leaveAndReturn } of returnPaths) {
    test(`keeps the conversation after ${name}`, async ({ page, api }) => {
      const hydrationErrors = watchHydrationErrors(page);
      await page.goto('/chat');
      const log = conversationLog(page);
      await askQuestion(page, firstQuestion);
      await expect(log.getByText(answerText)).toBeVisible();
      await askQuestion(page, secondQuestion);
      await expect(log.getByText(answerText)).toHaveCount(2);
      await expect(questionInput(page)).toBeEnabled();

      await leaveAndReturn(page);

      await expect(page).toHaveURL('/chat');
      await expect(log.getByText(firstQuestion, { exact: true })).toBeVisible();
      await expect(log.getByText(secondQuestion, { exact: true })).toBeVisible();
      const text = (await log.textContent()) ?? '';
      expect(text.indexOf(firstQuestion)).toBeLessThan(text.indexOf(secondQuestion));
      await expect(log.getByText(answerText)).toHaveCount(2);
      await expect(log.getByRole('button', { name: 'View on Graph' })).toHaveCount(2);
      await expect(log.getByRole('list', { name: 'Sources' })).toHaveCount(2);
      await expect(log.getByText(interrupted)).toHaveCount(0);
      await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toHaveCount(0);
      // Nothing was asked again
      expect(api.calls('POST /ask/stream')).toHaveLength(2);
      expect(hydrationErrors).toEqual([]);
    });
  }

  test('restores the conversation on reload without showing the welcome screen first', async ({
    page,
  }) => {
    await page.goto('/chat');
    await askQuestion(page, firstQuestion);
    await expect(conversationLog(page).getByText(answerText)).toBeVisible();
    const welcomeShown = await watchWelcomeScreen(page);

    await page.reload();

    await expect(conversationLog(page).getByText(answerText)).toBeVisible();
    expect(await welcomeShown()).toBe(false);
  });

  test('restores the conversation on reload in a new log, scrolled to its end', async ({
    page,
    api,
  }) => {
    await page.setViewportSize({ width: 375, height: 667 });
    api.on('POST /ask/stream', { body: tutorStream(longAnswer), contentType: 'text/event-stream' });
    await page.goto('/chat');
    const log = conversationLog(page);
    await askQuestion(page, firstQuestion);
    await expect(log.getByText(/^Paragraph 14:/)).toBeVisible();
    const logAdditions = await watchLogAdditions(page);

    await page.reload();

    await expect(log.getByText(/^Paragraph 14:/)).toBeVisible();
    // The log is a live region: the restored messages come with a new log element, so they
    // are not added to the empty one of the first render and read out as new
    expect(await logAdditions()).toBe(0);
    // The newest message is in view, as before the reload
    expect(await log.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    await expect
      .poll(() => log.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight))
      .toBeLessThanOrEqual(1);

    // A message asked after the restore is added to the log, and the count sees it
    await askQuestion(page, secondQuestion);
    await expect(log.getByText(secondQuestion, { exact: true })).toBeVisible();
    expect(await logAdditions()).toBeGreaterThan(0);
  });

  test('marks an answer cut off by a reload as interrupted, keeps the earlier messages and retries', async ({
    page,
    api,
  }) => {
    const hydrationErrors = watchHydrationErrors(page);
    await page.goto('/chat');
    const log = conversationLog(page);
    await askQuestion(page, firstQuestion);
    await expect(log.getByText(answerText)).toBeVisible();

    // The second answer never arrives (a slow model) and the page is reloaded meanwhile
    api.on('POST /ask/stream', () => new Promise<never>(() => {}));
    await askQuestion(page, secondQuestion);
    await expect(page.getByText('Thinking...')).toBeVisible();
    await page.reload();

    await expect(log.getByText(firstQuestion, { exact: true })).toBeVisible();
    await expect(log.getByText(answerText)).toHaveCount(1);
    await expect(log.getByText(secondQuestion, { exact: true })).toHaveCount(1);
    await expect(log.getByText(interrupted)).toBeVisible();
    // Only the complete answer shows its sources and graph concepts
    await expect(log.getByRole('button', { name: 'View on Graph' })).toHaveCount(1);
    await expect(page.getByText('Thinking...')).toHaveCount(0);
    await expect(log).toHaveAttribute('aria-busy', 'false');
    await expect(questionInput(page)).toBeEnabled();
    expect(hydrationErrors).toEqual([]);

    // Retry asks the same question in the same subject, in the same bubble
    api.on('POST /ask/stream', () => ({ body: tutorStream(), contentType: 'text/event-stream' }));
    await log.getByRole('button', { name: 'Retry' }).click();

    await expect(log.getByText(answerText)).toHaveCount(2);
    await expect(log.getByText(interrupted)).toHaveCount(0);
    await expect(log.getByText(secondQuestion, { exact: true })).toHaveCount(1);
    const requests = api.calls('POST /ask/stream');
    expect(requests).toHaveLength(3);
    expect(requests[2].postDataJSON()).toEqual({
      question: secondQuestion,
      use_kg_expansion: true,
      top_k: 5,
      subject: 'us_history',
    });
  });

  test('marks an answer cut off by leaving the page as interrupted', async ({ page, api }) => {
    await page.goto('/chat');
    api.on('POST /ask/stream', () => new Promise<never>(() => {}));
    await askQuestion(page, firstQuestion);
    await expect(page.getByText('Thinking...')).toBeVisible();

    const nav = page.getByRole('navigation', { name: 'Main' });
    await nav.getByRole('link', { name: 'Graph', exact: true }).click();
    await expect(page).toHaveURL('/graph');
    await nav.getByRole('link', { name: 'AI Tutor', exact: true }).click();

    const log = conversationLog(page);
    await expect(log.getByText(firstQuestion, { exact: true })).toBeVisible();
    await expect(log.getByText(interrupted)).toBeVisible();
    await expect(log.getByRole('button', { name: 'Retry' })).toBeEnabled();
    await expect(questionInput(page)).toBeEnabled();
  });

  test('New conversation clears the conversation, from the keyboard', async ({ page }) => {
    await page.goto('/chat');
    const log = conversationLog(page);
    await askQuestion(page, firstQuestion);
    await expect(log.getByText(answerText)).toBeVisible();

    // Tab from the top of the page reaches the button
    const newConversation = page.getByRole('button', { name: 'New conversation' });
    await page.getByRole('link', { name: 'Skip to main content' }).focus();
    for (let presses = 0; presses < 20; presses++) {
      if (await newConversation.evaluate((button) => button === document.activeElement)) break;
      await page.keyboard.press('Tab');
    }
    await expect(newConversation).toBeFocused();

    // Escape cancels and returns focus to the button
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Start a new conversation?' });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(newConversation).toBeFocused();
    await expect(log.getByText(answerText)).toBeVisible();

    await page.keyboard.press('Enter');
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(dialog.getByRole('button', { name: 'Clear conversation' })).toBeFocused();
    await page.keyboard.press('Enter');

    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toBeVisible();
    await expect(log.getByText(firstQuestion, { exact: true })).toHaveCount(0);
    await expect(newConversation).toHaveCount(0);
    await expect(questionInput(page)).toBeFocused();

    // Cleared in the tab's storage too, so a reload does not bring it back
    expect(await savedConversation(page)).toEqual({ state: { conversations: {} }, version: 1 });
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toBeVisible();
    await expect(log.getByText(firstQuestion, { exact: true })).toHaveCount(0);
  });
});

// #355 with the phone navigation (#359): New conversation stays reachable in the chat's header
// below the Menu button breakpoint and at 768 px, and nothing scrolls sideways
for (const viewport of [
  { width: 320, height: 568 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
]) {
  test.describe(`Chat conversation at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('keeps New conversation reachable without sideways scrolling', async ({ page, api }) => {
      api.on('POST /ask/stream', { body: tutorStream(longAnswer), contentType: 'text/event-stream' });
      const log = page.getByRole('log', { name: 'Conversation' });
      const menuButton = page.getByRole('navigation', { name: 'Main' }).getByRole('button', {
        name: 'Menu',
      });
      const newConversation = page.getByRole('button', { name: 'New conversation' });

      await page.goto('/chat');
      await expectNoSidewaysScroll(page);
      await questionInput(page).fill('What caused the American Revolution?');
      await page.getByRole('button', { name: 'Send' }).click();
      await expect(log.getByText(/^Paragraph 14:/)).toBeVisible();
      await expect(log).toHaveAttribute('aria-busy', 'false');

      // Also once the conversation is restored by a reload
      for (const step of ['answered', 'reloaded']) {
        if (step === 'reloaded') {
          await page.reload();
          await expect(log.getByText(/^Paragraph 14:/)).toBeAttached();
        }
        await expect(newConversation, step).toBeInViewport({ ratio: 1 });
        await expect(page.getByRole('checkbox', { name: 'KG Expansion' }), step).toBeAttached();
        await expect(questionInput(page), step).toBeInViewport({ ratio: 1 });
        await expect(page.getByRole('button', { name: 'Send' }), step).toBeInViewport({ ratio: 1 });
        await expect(page.getByText(standsAlone), step).toBeInViewport({ ratio: 1 });
        if (viewport.width < 768) {
          await expect(menuButton, step).toBeInViewport({ ratio: 1 });
        } else {
          await expect(menuButton, step).toBeHidden();
        }
        await expectNoSidewaysScroll(page);
      }

      // With the menu open
      if (viewport.width < 768) {
        await menuButton.click();
        await expect(menuButton).toHaveAttribute('aria-expanded', 'true');
        await expectNoSidewaysScroll(page);
        await page.keyboard.press('Escape');
        await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
      }

      await newConversation.click();
      const dialog = page.getByRole('dialog', { name: 'Start a new conversation?' });
      const clear = dialog.getByRole('button', { name: 'Clear conversation' });
      await expect(clear).toBeInViewport({ ratio: 1 });
      await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeInViewport({ ratio: 1 });
      await expectNoSidewaysScroll(page);
      await clear.click();

      await expect(page.getByRole('heading', { name: 'Welcome to the AI Tutor!' })).toBeVisible();
      await expect(newConversation).toHaveCount(0);
      await expectNoSidewaysScroll(page);
    });
  });
}
