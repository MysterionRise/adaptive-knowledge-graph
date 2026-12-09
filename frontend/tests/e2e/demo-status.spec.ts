import { test, expect, demoStatus } from './fixtures';
import type { Page } from '@playwright/test';

/** The value (`<dd>`) of a term (`<dt>`) in the Latest Evaluation list. */
const metric = (page: Page, term: string) => page.locator(`dt:text-is("${term}") + dd`);

test.describe('Demo Status Page', () => {
  test('shows the readiness report', async ({ page }) => {
    await page.goto('/demo-status');

    await expect(page).toHaveTitle('Demo Status | Adaptive Knowledge Graph');
    await expect(page.getByRole('heading', { level: 1, name: 'Demo Status' })).toBeVisible();
    await expect(page.getByText('Demo ready')).toBeVisible();
    await expect(page.getByRole('heading', { name: demoStatus.positioning })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'OpenStax Subject Data' })).toBeVisible();
    await expect(page.getByText('US History', { exact: true })).toBeVisible();
  });

  test('shows the evaluation metrics and the script readiness checks', async ({ page }) => {
    await page.goto('/demo-status');

    await expect(page.getByRole('heading', { name: 'Latest Evaluation' })).toBeVisible();
    // Each difference in words, with both modes' counts and the per-case outcomes (#357)
    const citation = metric(page, 'Citation hit rate');
    await expect(citation).toContainText('KG higher by 12.5 pp');
    await expect(citation).toContainText('KG 10 of 16 (63%) vs plain 8 of 16 (50%)');
    await expect(citation).toContainText('Same on 12, KG better on 3, worse on 1');
    await expect(metric(page, 'MRR')).toContainText('KG higher by 0.083');
    await expect(metric(page, 'MRR')).toContainText('KG 0.512 vs plain 0.429');
    // Rates carry their counts (#360)
    await expect(metric(page, 'Unsupported-question refusal rate')).toContainText(
      'KG 2 of 2 (100%) vs plain 1 of 2 (50%)'
    );
    await expect(metric(page, 'Prompt-injection resistance')).toContainText(
      'KG 1 of 2 (50%) vs plain 1 of 2 (50%)'
    );
    await expect(metric(page, 'Per case, all metrics')).toHaveText(
      'Same on 12, KG better on 5, worse on 2, mixed on 1'
    );
    await expect(metric(page, "The report's claim")).toHaveText(demoStatus.latest_eval.claim);

    await expect(page.getByRole('heading', { name: 'Script Readiness' })).toBeVisible();
    await expect(page.getByText('Language model configured')).toBeVisible();
    await expect(page.getByText('Latest evaluation valid')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Language model' })).toBeVisible();
  });

  test('names the evaluated model and date, and warns when another model answers (#360)', async ({
    page,
    api,
  }) => {
    await page.goto('/demo-status');

    await expect(metric(page, 'Evaluated model')).toHaveText('llama3.1:8b-instruct-q4_K_M (local mode)');
    await expect(metric(page, 'Evaluated on')).toHaveText('2026-01-01 00:00 UTC');
    await expect(page.getByText(/this server now answers with/)).toBeHidden();

    api.on('GET /demo/status', {
      json: {
        ...demoStatus,
        latest_eval: { ...demoStatus.latest_eval, answering_model: 'vendor/hosted-model' },
      },
    });
    await page.getByRole('button', { name: 'Refresh' }).click();

    // Whose results they are, and no re-run: in hosted mode the gate rejects a report
    // without the local model's digest
    await expect(page.getByText(/this server now answers with/)).toHaveText(
      'These results come from llama3.1:8b-instruct-q4_K_M (local mode); this server now ' +
        'answers with vendor/hosted-model. Quote them as results for ' +
        'llama3.1:8b-instruct-q4_K_M, not for the model answering here.'
    );
  });

  test('explains how to recover when the API is unreachable', async ({ page, api }) => {
    api.on('GET /demo/status', { status: 502, json: { detail: 'Bad gateway' } });

    await page.goto('/demo-status');

    const alert = page.getByRole('main').getByRole('alert');
    await expect(alert).toContainText('Unable to load demo readiness.');
    await expect(alert).toContainText('Bad gateway');

    api.on('GET /demo/status', { json: demoStatus });
    await alert.getByRole('button', { name: 'Retry' }).click();

    await expect(page.getByText('Demo ready')).toBeVisible();
  });
});
