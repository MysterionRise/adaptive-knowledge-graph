import { test, expect } from '@playwright/test';
import { isOllamaAvailable, LLM_TIMEOUT, DATA_TIMEOUT } from './helpers';

test.describe('Comparison Page — Integration', () => {
  test('should show subject-aware example questions', async ({ page }) => {
    await page.goto('/comparison');

    // Default subject (us_history) should show relevant examples
    await expect(
      page.getByText('Why did colonists protest with the Boston Tea Party?')
    ).toBeVisible({ timeout: DATA_TIMEOUT });
    await expect(
      page.getByText('Why was the Spanish-American War significant for U.S. foreign policy?')
    ).toBeVisible();
  });

  test('should fill input when clicking an example question', async ({ page }) => {
    await page.goto('/comparison');

    // Click an example question button
    const exampleBtn = page.locator('button', {
      hasText: 'Why did colonists protest with the Boston Tea Party?',
    });
    await exampleBtn.click();

    // Input should be populated
    const input = page.locator('#question');
    await expect(input).toHaveValue('Why did colonists protest with the Boston Tea Party?');

    // Compare button should be enabled
    const compareBtn = page.getByRole('button', { name: /Compare Approaches/i });
    await expect(compareBtn).toBeEnabled();
  });

  test('should update examples when switching subjects', async ({ page }) => {
    await page.goto('/comparison');

    // Verify US History examples
    await expect(
      page.getByText('Why did colonists protest with the Boston Tea Party?')
    ).toBeVisible({ timeout: DATA_TIMEOUT });

    // Switch to Economics
    await page.locator('[aria-haspopup="listbox"]').click();
    await page.getByRole('option', { name: /Economics/i }).click();

    // Verify Economics examples appear
    await expect(
      page.getByText('How do supply and demand determine prices?')
    ).toBeVisible({ timeout: DATA_TIMEOUT });

    // US History example should no longer be visible
    await expect(
      page.getByText('Why did colonists protest with the Boston Tea Party?')
    ).not.toBeVisible();
  });

  test('should run a full KG vs RAG comparison', async ({ page }) => {
    const ollama = await isOllamaAvailable();
    test.skip(!ollama, 'Ollama is not available — skipping LLM test');
    test.setTimeout(LLM_TIMEOUT);

    await page.goto('/comparison');

    // Enter a question
    const input = page.locator('#question');
    await input.fill('Why did colonists protest with the Boston Tea Party?');

    // Click Compare
    await page.getByRole('button', { name: /Compare Approaches/i }).click();

    // Loading indicator should appear
    await expect(page.getByText('Comparing...')).toBeVisible({ timeout: 10_000 });

    // Wait for both panels to appear (use border-2 to distinguish panels from input)
    const kgPanel = page.locator('.border-2.border-green-300');
    const ragPanel = page.locator('.border-2.border-gray-300');

    await expect(kgPanel).toBeVisible({ timeout: LLM_TIMEOUT });
    await expect(ragPanel).toBeVisible({ timeout: LLM_TIMEOUT });

    // Both panels should have "Answer:" text
    await expect(kgPanel.getByText('Answer:')).toBeVisible({ timeout: 10_000 });
    await expect(ragPanel.getByText('Answer:')).toBeVisible({ timeout: 10_000 });

    // Both panels list their sources and show the stats of a finished comparison
    for (const panel of [kgPanel, ragPanel]) {
      await expect(panel.getByRole('list', { name: 'Sources' })).toBeVisible();
      await expect(panel.getByText('Shared sources', { exact: true })).toBeVisible();
      await expect(panel.getByText('Answer time', { exact: true })).toBeVisible();
    }
    await expect(page.getByRole('region', { name: 'Source overlap' })).toBeVisible();

    // KG panel should show expanded concepts. The box only appears when there are some; the
    // chips are matched with `inline-block` because the "Only with KG" marks on sources share
    // their colours.
    await expect(kgPanel.getByRole('heading', { name: /^Concepts used \(\d+\):$/ })).toBeVisible();
    const conceptChips = kgPanel.locator('.inline-block.bg-green-100.text-green-800');
    const chipCount = await conceptChips.count();
    expect(chipCount).toBeGreaterThan(0);
  });
});
