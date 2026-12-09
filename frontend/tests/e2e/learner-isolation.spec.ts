/**
 * Each browser keeps its own learner (#350).
 *
 * The API keeps profiles by `student_id` and uses its "default" learner when a request names
 * none. The interface used to name none, so every visitor saw, and changed, one shared profile.
 * Here two browser contexts (two browsers, as far as the page can tell) talk to one stubbed
 * backend (`StudentProfiles`): the second starts with no progress, and the first keeps its
 * progress after a reload.
 */
import type { Browser, Page } from '@playwright/test';
import { test, expect, installApiMock, learnerOf, StudentProfiles, type ApiMock } from './fixtures';

const LEARNER_ID = /^l-[0-9a-f]{32}$/;
const TOPIC = 'The American Revolution';

interface Visitor {
  page: Page;
  api: ApiMock;
  /** Uncaught errors in the page. */
  errors: Error[];
}

/** A browser context of its own (its own localStorage) on the shared backend. */
async function newVisitor(browser: Browser, students: StudentProfiles): Promise<Visitor> {
  const context = await browser.newContext();
  const page = await context.newPage();
  const errors: Error[] = [];
  page.on('pageerror', (error) => errors.push(error));
  const api = await installApiMock(page, students);
  return { page, api, errors };
}

/** The mastery card of the assessment form: "Personalized for You", the level and the answers. */
const masteryCard = (page: Page) =>
  page
    .getByText('Personalized for You')
    .locator('xpath=ancestor::div[contains(@class, "rounded-lg")][1]');

/**
 * Answer the stubbed quiz's single question correctly and close the results. The page shows
 * the API's reply, 0.615 (62%), and the profile sends the same rounded level after a reload.
 * The checks here are on the level only; the tests check the answers shown after checking
 * which learner the page shows.
 */
async function answerOneQuestion(page: Page) {
  await page.getByRole('button', { name: 'Start Adaptive Assessment' }).click();
  await page.getByRole('button', { name: /^The Stamp Act/ }).click();
  await page.getByRole('button', { name: 'Submit Answer' }).click();
  await expect(page.locator('p').filter({ hasText: /^Mastery:/ })).toHaveText(/^Mastery: 62%/);
  await page.getByRole('button', { name: 'Finish Quiz' }).click();
  const results = page.getByRole('dialog', { name: 'Great Job!' });
  await expect(results.getByText(/^Current Mastery:/)).toHaveText(/^Current Mastery: 62%/);
  await results.getByRole('button', { name: 'Close results' }).click();
}

test.describe('Learner per browser', () => {
  test('a second browser starts with no progress, and the first keeps its own', async ({
    browser,
  }) => {
    const students = new StudentProfiles();
    const first = await newVisitor(browser, students);
    const second = await newVisitor(browser, students);

    // The first browser answers a question
    await first.page.goto('/assessment');
    await expect(masteryCard(first.page)).toContainText('30%');
    await answerOneQuestion(first.page);
    await expect(masteryCard(first.page)).toContainText('62%');

    // A second browser sees none of it. The card shows 30% and no answers before the profile
    // arrives, so the checks wait for it: the first browser's record would show 62% here
    const secondProfile = second.page.waitForResponse(
      (response) =>
        response.request().method() === 'GET' &&
        new URL(response.url()).pathname === '/api/v1/student/profile'
    );
    await second.page.goto('/assessment');
    await (await secondProfile).finished();
    await expect(masteryCard(second.page)).toContainText('30%');
    await expect(masteryCard(second.page)).toContainText('To Learn · No answers yet');
    expect(second.api.calls('GET /student/profile')).toHaveLength(1);

    const firstId = learnerOf(first.api.calls('GET /student/profile')[0]);
    const secondId = learnerOf(second.api.calls('GET /student/profile')[0]);
    expect(secondId).not.toBe(firstId);
    expect(firstId).toMatch(LEARNER_ID);
    expect(secondId).toMatch(LEARNER_ID);

    // The first shows the answer its level rests on
    await expect(masteryCard(first.page)).toContainText('In Progress · 1 answer, 1 correct');

    // The first browser keeps its learner, and its progress, after a reload: the profile
    // sends the level rounded like the reply to the answer, so the page still shows 62%
    await first.page.reload();
    await expect(masteryCard(first.page)).toContainText('62%');
    await expect(masteryCard(first.page)).toContainText('In Progress · 1 answer, 1 correct');
    const firstRequests = [
      ...first.api.calls('GET /student/profile'),
      ...first.api.calls('POST /student/mastery'),
      ...first.api.calls('POST /quiz/generate-adaptive'),
    ];
    expect(new Set(firstRequests.map(learnerOf))).toEqual(new Set([firstId]));
    expect(first.api.calls('POST /quiz/recommendations')[0].postDataJSON().student_id).toBe(
      firstId
    );

    // The second browser's progress is its own too
    await answerOneQuestion(second.page);
    await first.page.reload();
    await expect(masteryCard(first.page)).toContainText('1 answer, 1 correct');

    for (const visitor of [first, second]) {
      expect(visitor.api.unhandled, 'requests without an e2e stub').toEqual([]);
      expect(visitor.errors, 'uncaught errors in the page').toEqual([]);
      await visitor.page.context().close();
    }
  });

  test('Reset Profile resets only this browser\'s learner', async ({ browser }) => {
    const students = new StudentProfiles();
    const first = await newVisitor(browser, students);
    const second = await newVisitor(browser, students);

    await first.page.goto('/assessment');
    await answerOneQuestion(first.page);
    await second.page.goto('/assessment');
    await answerOneQuestion(second.page);

    await second.page.getByRole('button', { name: 'Reset Profile (Demo)' }).click();
    await expect(second.page.getByText('Profile reset to initial state')).toBeVisible();
    await expect(masteryCard(second.page)).toContainText('30%');

    // The first browser's learner keeps its answer
    await first.page.reload();
    await expect.poll(() => first.api.calls('GET /student/profile').length).toBe(2);
    await expect(masteryCard(first.page)).toContainText('62%');
    await expect(masteryCard(first.page)).toContainText('In Progress · 1 answer, 1 correct');
    await expect(masteryCard(second.page)).toContainText('To Learn · No answers yet');
    expect(learnerOf(second.api.calls('POST /student/reset')[0])).toBe(
      learnerOf(second.api.calls('GET /student/profile')[0])
    );

    for (const visitor of [first, second]) {
      expect(visitor.api.unhandled, 'requests without an e2e stub').toEqual([]);
      expect(visitor.errors, 'uncaught errors in the page').toEqual([]);
      await visitor.page.context().close();
    }
  });
});
