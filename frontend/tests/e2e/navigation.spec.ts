import type { Locator, Page } from '@playwright/test';
import { test, expect } from './fixtures';

const pages = [
  { link: 'Graph', url: '/graph', heading: 'Knowledge Graph Visualization' },
  { link: 'AI Tutor', url: '/chat', heading: 'AI Tutor Chat' },
  { link: 'Compare', url: '/comparison', heading: 'KG-RAG vs Regular RAG Comparison' },
  { link: 'Assessment', url: '/assessment', heading: 'Adaptive Assessment Engine' },
  { link: 'Demo Status', url: '/demo-status', heading: 'Demo Status' },
  { link: 'About', url: '/about', heading: 'About' },
];

test.describe('Navigation', () => {
  test('reaches every page from the navigation bar', async ({ page }) => {
    await page.goto('/');
    const nav = page.getByRole('navigation', { name: 'Main' });

    for (const { link, url, heading } of pages) {
      await nav.getByRole('link', { name: link, exact: true }).click();

      await expect(page).toHaveURL(url);
      await expect(page.getByRole('heading', { level: 1, name: heading, exact: true })).toBeVisible();
      await expect(nav.getByRole('link', { name: link, exact: true })).toHaveAttribute(
        'aria-current',
        'page'
      );
    }

    await nav.getByRole('link', { name: 'Adaptive Knowledge Graph' }).click();
    await expect(page).toHaveURL('/');
  });

  test('offers a skip link to the main content', async ({ page }) => {
    await page.goto('/about');

    await page.keyboard.press('Tab');
    const skipLink = page.getByRole('link', { name: 'Skip to main content' });
    await expect(skipLink).toBeFocused();
    await expect(skipLink).toBeVisible();

    await page.keyboard.press('Enter');
    await expect(page).toHaveURL('/about#main-content');
  });

  test('shows a not-found page for unknown addresses', async ({ page }) => {
    const response = await page.goto('/no-such-page');

    expect(response?.status()).toBe(404);
    await expect(page).toHaveTitle('Page not found | Adaptive Knowledge Graph');
    await expect(page.getByRole('heading', { level: 1, name: 'Page not found' })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();

    await page.getByRole('link', { name: 'Go to the home page' }).click();
    await expect(page).toHaveURL('/');
  });

  test('shows accurate project information on the About page', async ({ page }) => {
    await page.goto('/about');

    await expect(page).toHaveTitle('About | Adaptive Knowledge Graph');
    await expect(page.getByRole('main')).not.toContainText(/FERPA|GDPR|RTX|WebSocket/);
    await expect(page.getByText(/server-sent events for streamed answers/)).toBeVisible();
  });
});

// The whole page fits the window: nothing scrolls sideways (WCAG 1.4.10 Reflow).
async function expectNoSidewaysScroll(page: Page) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollWidth, 'page width').toBe(clientWidth);
}

/** Open `url` and wait until its heading and the subject picker are on the page. */
async function openPage(page: Page, url: string, heading: string) {
  await page.goto(url);
  await expect(page.getByRole('heading', { level: 1, name: heading, exact: true })).toBeVisible();
  // Below md the picker sits in the closed menu
  await expect(
    page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('button', { name: /^Subject:/, includeHidden: true })
  ).toBeAttached();
}

// Width of the fades at the edges of the list that scrolls (1.5rem)
const FADE_PX = 24;

/**
 * From md up the list fades out at each side where links are out of view, and `link` is clear
 * of those fades. Retried, since the fade follows scroll events.
 */
async function expectFadesToFollowScroll(list: Locator, link: Locator) {
  await expect(async () => {
    const state = await list.evaluate((element) => ({
      scrollLeft: element.scrollLeft,
      maxScroll: element.scrollWidth - element.clientWidth,
      mask: getComputedStyle(element).maskImage,
    }));
    const start = state.scrollLeft > 1;
    const end = state.scrollLeft < state.maxScroll - 1;
    // A gradient from transparent at each faded side (Chromium gives the direction in degrees)
    if (start && end) expect(state.mask).toMatch(/^linear-gradient\((90deg|to right), .*calc\(/);
    else if (start) expect(state.mask).toMatch(/^linear-gradient\((90deg|to right), (?!.*calc\()/);
    else if (end) expect(state.mask).toMatch(/^linear-gradient\((270deg|to left), (?!.*calc\()/);
    else expect(state.mask).toBe('none');

    const listBox = await list.boundingBox();
    const linkBox = await link.boundingBox();
    if (!listBox || !linkBox) throw new Error('list or link not rendered');
    if (start) expect(linkBox.x).toBeGreaterThanOrEqual(listBox.x + FADE_PX - 1);
    if (end) expect(linkBox.x + linkBox.width).toBeLessThanOrEqual(listBox.x + listBox.width - FADE_PX + 1);
  }).toPass({ timeout: 5_000 });
}

const allPages = [
  { url: '/', heading: 'Adaptive Knowledge Graph' },
  ...pages.map(({ url, heading }) => ({ url, heading })),
  { url: '/no-such-page', heading: 'Page not found' },
];

for (const viewport of [
  { width: 320, height: 568 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
]) {
  test.describe(`Navigation on a ${viewport.width} px phone`, () => {
    test.use({ viewport });

    test('reaches every page from the menu', async ({ page }) => {
      await openPage(page, '/', 'Adaptive Knowledge Graph');
      const nav = page.getByRole('navigation', { name: 'Main' });
      const menuButton = nav.getByRole('button', { name: 'Menu' });

      for (const { link, url, heading } of pages) {
        await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
        await expect(nav.getByRole('link', { name: link, exact: true })).toBeHidden();
        await menuButton.click();
        await expect(menuButton).toHaveAttribute('aria-expanded', 'true');
        for (const other of pages) {
          await expect(nav.getByRole('link', { name: other.link, exact: true })).toBeInViewport({
            ratio: 1,
          });
        }
        await expectNoSidewaysScroll(page);

        await nav.getByRole('link', { name: link, exact: true }).click();

        await expect(page).toHaveURL(url);
        await expect(page.getByRole('heading', { level: 1, name: heading, exact: true })).toBeVisible();
        await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
        await expect(menuButton).toBeFocused();
        const current = nav.getByRole('link', { name: link, exact: true, includeHidden: true });
        await expect(current).toBeHidden();
        await expect(current).toHaveAttribute('aria-current', 'page');
      }

      await nav.getByRole('link', { name: 'Adaptive Knowledge Graph' }).click();
      await expect(page).toHaveURL('/');
    });

    test('fits every page into the window', async ({ page }) => {
      for (const { url, heading } of allPages) {
        await openPage(page, url, heading);
        await expect(page.getByRole('link', { name: 'Adaptive Knowledge Graph' })).toBeInViewport();
        await expect(page.getByRole('button', { name: 'Menu' })).toBeInViewport({ ratio: 1 });
        await expectNoSidewaysScroll(page);
      }
    });

    test('offers the subject picker in the menu', async ({ page }) => {
      await openPage(page, '/about', 'About');
      const nav = page.getByRole('navigation', { name: 'Main' });
      const menuButton = nav.getByRole('button', { name: 'Menu' });
      await menuButton.click();

      const picker = nav.getByRole('button', { name: 'Subject: US History' });
      await expect(picker).toBeInViewport({ ratio: 1 });
      await picker.click();
      const listbox = page.getByRole('listbox', { name: 'Subjects' });
      await expect(listbox).toBeVisible();
      await expectNoSidewaysScroll(page);
      await expect(page.getByRole('heading', { level: 1, name: 'About', exact: true })).toBeInViewport({
        ratio: 1,
      });
      // The list opens under the button and fits the width of the window; on a short screen the
      // page scrolls down to it
      const box = await listbox.boundingBox();
      const pickerBox = await picker.boundingBox();
      expect(box?.x).toBe(pickerBox?.x);
      expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(viewport.width);
      await listbox.scrollIntoViewIfNeeded();
      await expect(listbox).toBeInViewport({ ratio: 1 });

      await listbox.getByRole('option', { name: /Economics/ }).click();
      await expect(nav.getByRole('button', { name: 'Subject: Economics' })).toBeFocused();
      await expect(menuButton).toHaveAttribute('aria-expanded', 'true');

      await page.keyboard.press('Escape');
      await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
      await expect(menuButton).toBeFocused();
    });
  });
}

test.describe('Navigation menu on a 375 px phone', () => {
  test.use({ viewport: { width: 375, height: 667 } });

  test('works with the keyboard alone', async ({ page }) => {
    await openPage(page, '/about', 'About');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });

    // Skip link, brand, menu button
    for (let i = 0; i < 3; i++) await page.keyboard.press('Tab');
    await expect(menuButton).toBeFocused();
    await expect(menuButton).toHaveAttribute('aria-controls', /.+/);

    await page.keyboard.press('Enter');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'true');
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeFocused();

    await page.keyboard.press('Escape');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await expect(menuButton).toBeFocused();

    await page.keyboard.press('Enter');
    for (let i = 0; i < 4; i++) await page.keyboard.press('Tab');
    await expect(nav.getByRole('link', { name: 'Demo Status', exact: true })).toBeFocused();
    await page.keyboard.press('Enter');

    await expect(page).toHaveURL('/demo-status');
    await expect(page.getByRole('heading', { level: 1, name: 'Demo Status', exact: true })).toBeVisible();
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await expect(menuButton).toBeFocused();
  });

  test('closes when focus or a click leaves the navigation', async ({ page }) => {
    await openPage(page, '/about', 'About');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });

    // Tab past the subject picker, the last item in the menu
    await menuButton.click();
    await nav.getByRole('button', { name: 'Subject: US History' }).focus();
    await page.keyboard.press('Tab');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');

    // A click on the page below the open menu
    await menuButton.click();
    await expect(menuButton).toHaveAttribute('aria-expanded', 'true');
    await page.mouse.click(187, 650);
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
  });

  test('stays closed after Back and Forward', async ({ page }) => {
    await openPage(page, '/about', 'About');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });
    await menuButton.click();
    await nav.getByRole('link', { name: 'Graph', exact: true }).click();
    await expect(page).toHaveURL('/graph');

    await menuButton.click();
    await expect(menuButton).toHaveAttribute('aria-expanded', 'true');
    await page.goBack();
    await expect(page).toHaveURL('/about');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await page.goForward();
    await expect(page).toHaveURL('/graph');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeHidden();
  });
});

for (const viewport of [
  { width: 768, height: 1024 },
  { width: 844, height: 390 },
]) {
  test.describe(`Navigation bar at ${viewport.width}x${viewport.height}`, () => {
    test.use({ viewport });

    test('keeps the current page in view', async ({ page }) => {
      const nav = page.getByRole('navigation', { name: 'Main' });

      for (const { link, url, heading } of pages) {
        await openPage(page, url, heading);
        const current = nav.getByRole('link', { name: link, exact: true });
        await expect(current).toHaveAttribute('aria-current', 'page');
        await expect(current).toBeInViewport({ ratio: 1 });
        await expect(nav.getByRole('button', { name: 'Menu' })).toBeHidden();
        await expectNoSidewaysScroll(page);
      }
    });

    test('shows that the list scrolls, and keeps the current page clear of the fades', async ({
      page,
    }) => {
      const nav = page.getByRole('navigation', { name: 'Main' });
      const list = nav.getByRole('list');

      for (const { link, url, heading } of pages) {
        await openPage(page, url, heading);
        await expectFadesToFollowScroll(list, nav.getByRole('link', { name: link, exact: true }));
      }
      // The links do not fit at this width: some page shows each fade
      await openPage(page, '/graph', 'Knowledge Graph Visualization');
      await expect(list).toHaveCSS('mask-image', /^linear-gradient\((270deg|to left), /);
      await openPage(page, '/about', 'About');
      await expect(list).toHaveCSS('mask-image', /^linear-gradient\((90deg|to right), /);
    });

    test('keeps a link focused with the keyboard clear of the fades', async ({ page }) => {
      await openPage(page, '/graph', 'Knowledge Graph Visualization');
      const nav = page.getByRole('navigation', { name: 'Main' });
      await nav.getByRole('link', { name: 'Adaptive Knowledge Graph' }).focus();

      for (const { link } of pages) {
        await page.keyboard.press('Tab');
        const focused = nav.getByRole('link', { name: link, exact: true });
        await expect(focused).toBeFocused();
        await expect(focused).toBeInViewport({ ratio: 1 });
        await expectFadesToFollowScroll(nav.getByRole('list'), focused);
      }
    });

    test('brings the current page back into view after Back', async ({ page }) => {
      await openPage(page, '/graph', 'Knowledge Graph Visualization');
      const nav = page.getByRole('navigation', { name: 'Main' });

      await nav.getByRole('link', { name: 'About', exact: true }).click();
      await expect(page).toHaveURL('/about');
      await expect(nav.getByRole('link', { name: 'About', exact: true })).toBeInViewport({ ratio: 1 });

      await page.goBack();
      await expect(page).toHaveURL('/graph');
      await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeInViewport({ ratio: 1 });
    });
  });
}

test.describe('Navigation at 200% zoom (1280x800 window)', () => {
  test.use({ viewport: { width: 640, height: 400 }, deviceScaleFactor: 2 });

  test('names the current page and marks it in the menu', async ({ page }) => {
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });

    for (const { link, url, heading } of pages) {
      await openPage(page, url, heading);
      await expect(nav.getByText(`Current page: ${link}`, { exact: true })).toBeInViewport({
        ratio: 1,
      });
      await expect(menuButton).toBeInViewport({ ratio: 1 });
      await expectNoSidewaysScroll(page);

      await menuButton.click();
      const current = nav.getByRole('link', { name: link, exact: true });
      await expect(current).toHaveAttribute('aria-current', 'page');
      await expect(current).toBeInViewport({ ratio: 1 });
      await page.keyboard.press('Escape');
      await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    }
  });
});

test.describe('Navigation bar at 1280x800', () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test('shows every link and the picker without a menu button', async ({ page }) => {
    await openPage(page, '/about', 'About');
    const nav = page.getByRole('navigation', { name: 'Main' });

    for (const { link } of pages) {
      await expect(nav.getByRole('link', { name: link, exact: true })).toBeInViewport({ ratio: 1 });
    }
    await expect(nav.getByRole('button', { name: 'Subject: US History' })).toBeInViewport({
      ratio: 1,
    });
    await expect(nav.getByRole('button', { name: 'Menu' })).toBeHidden();
    await expect(nav.getByText(/Current page:/)).toBeHidden();
    // Every link fits, so the list has no fade
    await expect(nav.getByRole('list')).toHaveCSS('mask-image', 'none');
    await expectNoSidewaysScroll(page);
  });
});
