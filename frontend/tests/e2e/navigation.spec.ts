import type { Locator, Page } from '@playwright/test';
import { test, expect, expectNoSidewaysScroll, deployment, subjects } from './fixtures';

const pages = [
  { link: 'Graph', url: '/graph', heading: 'Knowledge Graph Visualization' },
  { link: 'AI Tutor', url: '/chat', heading: 'AI Tutor Chat' },
  { link: 'Compare', url: '/comparison', heading: 'KG Expansion On and Off' },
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
    const thisDeployment = page.getByRole('region', { name: 'This Deployment' });
    await expect(thisDeployment).toContainText(`${deployment.model}, a local model run by Ollama`);
    await expect(thisDeployment).toContainText(`App version${deployment.app_version}`);
  });

  test('names the hosted model on the About page', async ({ page, api }) => {
    api.on('GET /demo/deployment', {
      json: {
        llm_mode: 'remote',
        hosted_llm: true,
        model: 'vendor/hosted-model-x',
        provider_host: 'llm.example.test',
        app_version: '0.4.0',
      },
    });

    await page.goto('/about');

    const thisDeployment = page.getByRole('region', { name: 'This Deployment' });
    await expect(thisDeployment).toContainText(
      'vendor/hosted-model-x, a hosted model via llm.example.test'
    );
    await expect(thisDeployment).toContainText('sent to the hosted provider (llm.example.test)');
    await expect(thisDeployment).not.toContainText(/\blocal\b/i);
  });
});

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
    // Focus stays where the click left it
    await expect(menuButton).not.toBeFocused();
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
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeFocused();
    await page.goBack();
    await expect(page).toHaveURL('/about');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    // Focus was on a link in the menu: it goes back to the button
    await expect(menuButton).toBeFocused();
    await page.goForward();
    await expect(page).toHaveURL('/graph');
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeHidden();
  });

  test('keeps focus in the bar when the window crosses the md breakpoint', async ({ page }) => {
    await openPage(page, '/assessment', 'Adaptive Assessment Engine');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });
    const current = nav.getByRole('link', { name: 'Assessment', exact: true });

    // The menu button is hidden from md up: focus moves to the current page's link
    await menuButton.focus();
    await page.setViewportSize({ width: 900, height: 667 });
    await expect(menuButton).toBeHidden();
    await expect(current).toBeFocused();
    await expect(current).toBeInViewport({ ratio: 1 });

    // The link is in the closed menu below md: focus moves to the menu button
    await page.setViewportSize({ width: 375, height: 667 });
    await expect(current).toBeHidden();
    await expect(menuButton).toBeFocused();
    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');

    // An open menu closes at md, and its focused link stays focused in the bar
    await page.keyboard.press('Enter');
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeFocused();
    await page.setViewportSize({ width: 900, height: 667 });
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeFocused();
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeVisible();
    await expect(
      nav.getByRole('button', { name: 'Menu', includeHidden: true })
    ).toHaveAttribute('aria-expanded', 'false');
  });

  test('closes the menu and the subject list with one click outside', async ({ page }) => {
    // A tall phone: the chat's question box is below the open list
    await page.setViewportSize({ width: 390, height: 844 });
    await openPage(page, '/chat', 'AI Tutor Chat');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });
    await menuButton.click();
    await nav.getByRole('button', { name: 'Subject: US History' }).click();
    const listbox = page.getByRole('listbox', { name: 'Subjects' });
    await expect(listbox).toBeVisible();

    const input = page.getByPlaceholder('Ask a question...');
    const box = await input.boundingBox();
    const listBox = await listbox.boundingBox();
    if (!box || !listBox) throw new Error('no question box or list');
    expect(box.y).toBeGreaterThan(listBox.y + listBox.height);
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);

    await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByRole('listbox', { includeHidden: true })).toHaveCount(0);
    // The click reached the question box
    await expect(input).toBeFocused();
    await page.keyboard.type('Why?');
    await expect(input).toHaveValue('Why?');
  });

  test('closes a subject list that a narrower window hides', async ({ page }) => {
    await page.setViewportSize({ width: 1024, height: 700 });
    await openPage(page, '/about', 'About');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const picker = nav.getByRole('button', { name: 'Subject: US History', includeHidden: true });
    await picker.click();
    await expect(page.getByRole('listbox', { name: 'Subjects' })).toBeVisible();

    await page.setViewportSize({ width: 375, height: 667 });
    const menuButton = nav.getByRole('button', { name: 'Menu' });
    await expect(menuButton).toBeFocused();
    await expect(picker).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByRole('listbox', { includeHidden: true })).toHaveCount(0);

    // The menu opens with the list closed, and the first tap on a link follows it
    await menuButton.click();
    await expect(picker).toBeVisible();
    await expect(page.getByRole('listbox', { includeHidden: true })).toHaveCount(0);
    await nav.getByRole('link', { name: 'Graph', exact: true }).click();
    await expect(page).toHaveURL('/graph');
  });

  test('names a subjects failure without opening the menu', async ({ page, api }) => {
    api.on('GET /subjects', { status: 500, json: { detail: 'Internal Server Error' } });
    const nav = page.getByRole('navigation', { name: 'Main' });
    const menuButton = nav.getByRole('button', { name: 'Menu' });
    const alert = nav.getByRole('alert');

    for (const width of [320, 375]) {
      await page.setViewportSize({ width, height: 667 });
      await page.goto('/about');
      await expect(page.getByRole('heading', { level: 1, name: 'About', exact: true })).toBeVisible();
      await expect(alert).toHaveText("Couldn't load subjects (Retry is in the menu)");
      await expect(alert).toBeInViewport({ ratio: 1 });
      await expect(menuButton).toHaveAttribute('aria-expanded', 'false');
      await expect(menuButton).toBeInViewport({ ratio: 1 });
      await expectNoSidewaysScroll(page);
    }

    // The menu has the picker's Retry
    api.on('GET /subjects', { json: subjects });
    await menuButton.click();
    await nav.getByRole('button', { name: 'Retry' }).click();
    await expect(nav.getByRole('button', { name: 'Subject: US History' })).toBeVisible();
    await expect(nav.getByRole('alert', { includeHidden: true })).toHaveCount(0);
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

    test('follows a click on the visible part of a link cut off at the edge of the list', async ({
      page,
    }) => {
      const nav = page.getByRole('navigation', { name: 'Main' });
      const list = nav.getByRole('list');
      let clicks = 0;

      for (const { link, url, heading } of pages) {
        await openPage(page, url, heading);
        const current = nav.getByRole('link', { name: link, exact: true });
        await expect(current).toBeInViewport({ ratio: 1 });
        // Links that are partly in view at the left or right edge of the list
        const cutOff = await list.evaluate((element) => {
          const listBox = element.getBoundingClientRect();
          return Array.from(element.querySelectorAll('a'))
            .filter((anchor) => {
              const box = anchor.getBoundingClientRect();
              return (
                (box.left < listBox.left && box.right > listBox.left + 1) ||
                (box.right > listBox.right && box.left < listBox.right - 1)
              );
            })
            .map((anchor) => anchor.textContent ?? '');
        });

        for (const [index, name] of cutOff.entries()) {
          if (index > 0) await openPage(page, url, heading);
          const target = pages.find((candidate) => candidate.link === name);
          const listBox = await list.boundingBox();
          const linkBox = await nav.getByRole('link', { name, exact: true }).boundingBox();
          if (!target || !listBox || !linkBox) throw new Error(`no link ${name} in the list`);
          // The middle of the part of the link that is in view, as a mouse or a finger would aim
          const left = Math.max(listBox.x, linkBox.x);
          const right = Math.min(listBox.x + listBox.width, linkBox.x + linkBox.width);
          await page.mouse.click((left + right) / 2, linkBox.y + linkBox.height / 2);

          await expect(page).toHaveURL(target.url);
          await expect(
            page.getByRole('heading', { level: 1, name: target.heading, exact: true })
          ).toBeVisible();
          clicks += 1;
        }
      }
      // The links do not fit at this width, so some page has a link cut off
      expect(clicks).toBeGreaterThan(0);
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

test.describe('Navigation bar at 900x600', () => {
  test.use({ viewport: { width: 900, height: 600 } });

  test('keeps a scroll of the list until the next page', async ({ page }) => {
    await openPage(page, '/graph', 'Knowledge Graph Visualization');
    const nav = page.getByRole('navigation', { name: 'Main' });
    const list = nav.getByRole('list');
    const scrollLeft = () => list.evaluate((element) => element.scrollLeft);
    // After a resize, the list's observers have run by the second frame
    const nextFrames = () =>
      page.evaluate(
        () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      );
    // The links do not fit, and the current page's link is the first. How far the list can
    // scroll depends on the font: less than 60 pixels with Liberation Sans (CI's Arial), more with
    // Inter or DejaVu Sans.
    const overflow = await list.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(overflow).toBeGreaterThan(40);
    expect(await scrollLeft()).toBe(0);

    await list.hover();
    await page.mouse.wheel(40, 0);
    await expect.poll(scrollLeft).toBe(40);

    // Another subject changes the width of the picker, and so of the list
    await nav.getByRole('button', { name: 'Subject: US History' }).click();
    await page.getByRole('option', { name: /Economics/ }).click();
    await expect(nav.getByRole('button', { name: 'Subject: Economics' })).toBeVisible();
    await nextFrames();
    expect(await scrollLeft()).toBe(40);
    // A narrower window
    await page.setViewportSize({ width: 880, height: 600 });
    await nextFrames();
    expect(await scrollLeft()).toBe(40);

    // The next page shows its link
    await nav.getByRole('link', { name: 'About', exact: true }).click();
    await expect(page).toHaveURL('/about');
    await expect(nav.getByRole('link', { name: 'About', exact: true })).toBeInViewport({ ratio: 1 });
    await page.goBack();
    await expect(page).toHaveURL('/graph');
    await expect(nav.getByRole('link', { name: 'Graph', exact: true })).toBeInViewport({ ratio: 1 });
  });
});

// A 1280x800 window, and one a little narrower inside (a window border or a side panel)
for (const viewport of [
  { width: 640, height: 400 },
  { width: 632, height: 395 },
]) {
  const windowSize = `${viewport.width * 2}x${viewport.height * 2}`;
  test.describe(`Navigation at 200% zoom (${windowSize} window)`, () => {
    test.use({ viewport, deviceScaleFactor: 2 });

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
}

/** The element shows all of its text: nothing is cut off with an ellipsis. */
async function expectNotTruncated(locator: Locator) {
  const { scrollWidth, clientWidth } = await locator.evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
  }));
  expect(clientWidth).toBeGreaterThan(0);
  expect(scrollWidth).toBeLessThanOrEqual(clientWidth);
}

// From 420 px the bar names the current page next to the brand, and both fit
for (const viewport of [
  { width: 420, height: 800 },
  { width: 430, height: 932 },
]) {
  test.describe(`Navigation on a ${viewport.width} px phone`, () => {
    test.use({ viewport });

    test('names the current page without cutting off the brand', async ({ page }) => {
      const nav = page.getByRole('navigation', { name: 'Main' });
      const brand = nav.getByRole('link', { name: 'Adaptive Knowledge Graph' });

      for (const { link, url, heading } of pages) {
        await openPage(page, url, heading);
        const label = nav.getByText(`Current page: ${link}`, { exact: true });
        await expect(label).toBeInViewport({ ratio: 1 });
        await expectNotTruncated(label);
        await expect(brand).toBeInViewport({ ratio: 1 });
        await expectNotTruncated(brand.locator('span'));
        await expect(nav.getByRole('button', { name: 'Menu' })).toBeInViewport({ ratio: 1 });
        await expectNoSidewaysScroll(page);
      }
    });
  });
}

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
    await expectNoSidewaysScroll(page);
  });
});
