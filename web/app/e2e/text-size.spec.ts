// Larger text (WCAG 1.4.4): at 200 % of the app's text size, in English and in Dutch (whose
// words are longer), no screen is wider than the phone and every navigation link stays on
// screen; at 130 % in Dutch the navigation links do not run into each other.
import { expect, test, type Page } from '@playwright/test';
import { fakeServer, SAMPLE_NOW } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

/** A favourite name of 40 letters without a space. */
const LONG_NAME = 'Werkwerkwerkwerkwerkwerkwerkwerkwerkwerk';

/**
 * The reader's text size, as a percentage of the app's own (112.5 % of the browser's default):
 * the root size a phone set to larger text gives. Set after loading; screens are changed by
 * the address's hash, so it stays.
 */
async function textSize(page: Page, percentOfApp: number): Promise<void> {
  await page.evaluate(
    (size) => {
      document.documentElement.style.fontSize = `${size}%`;
    },
    (112.5 * percentOfApp) / 100,
  );
}

/** Change screens without reloading the page. */
async function go(page: Page, hash: string): Promise<void> {
  await page.evaluate((h) => {
    window.location.hash = h;
  }, hash);
}

/**
 * No sideways scrolling; every navigation link inside the viewport, its label not cut off, and
 * not running into the next one.
 */
async function fits(page: Page, where: string): Promise<void> {
  await page.waitForTimeout(150);
  const r = await page.evaluate(() => ({
    width: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
    links: [...document.querySelectorAll<HTMLElement>('.bottom-nav a')].map((a) => {
      const b = a.getBoundingClientRect();
      return {
        text: (a.textContent ?? '').trim(),
        left: b.left,
        right: b.right,
        clipped: a.scrollWidth > a.clientWidth + 1,
      };
    }),
    // The sticky buttons at the bottom of a screen that are on screen, and whether the
    // navigation covers any of them.
    covered: (() => {
      const nav = document.querySelector('.bottom-nav')?.getBoundingClientRect();
      if (nav === undefined) {
        return [];
      }
      return [...document.querySelectorAll<HTMLElement>('.bottom-actions .button')]
        .filter((b) => {
          const r = b.getBoundingClientRect();
          return r.height > 0 && r.top < window.innerHeight && r.bottom > nav.top + 0.5;
        })
        .map((b) => (b.textContent ?? '').trim());
    })(),
  }));
  expect
    .soft(r.scrollWidth, `${where}: the page is wider than the screen`)
    .toBeLessThanOrEqual(r.width);
  expect.soft(r.covered, `${where}: the navigation covers a button`).toEqual([]);
  for (const [i, link] of r.links.entries()) {
    expect.soft(link.left, `${where}: "${link.text}" starts off screen`).toBeGreaterThanOrEqual(0);
    expect
      .soft(link.right, `${where}: "${link.text}" ends off screen`)
      .toBeLessThanOrEqual(r.width + 0.5);
    expect.soft(link.clipped, `${where}: "${link.text}" is cut off`).toBe(false);
    const next = r.links[i + 1];
    if (next !== undefined) {
      expect
        .soft(link.right, `${where}: "${link.text}" runs into "${next.text}"`)
        .toBeLessThanOrEqual(next.left + 0.5);
    }
  }
}

for (const locale of ['en-GB', 'nl-NL'] as const) {
  test.describe(`200 % text, ${locale}`, () => {
    test.use({ locale });

    test('every screen fits the phone', async ({ page }) => {
      test.setTimeout(90_000);
      await page.clock.setFixedTime(SAMPLE_NOW * 1000);
      const server = await fakeServer(page);
      server.favourites = [
        { fromId: 'stoparea:17964', toId: 'stoparea:17843', label: LONG_NAME, available: true },
      ];
      await page.goto('/');
      await expect(page.locator('#search-title')).toBeVisible();
      await textSize(page, 200);
      await fits(page, 'search');
      await page.locator('.day-chips label').nth(1).click();
      await expect(page.locator('.time-selects')).toBeVisible();
      await fits(page, 'search with a time');
      await page.locator('.day-chips label').first().click();

      await page.locator('.station-picker input').nth(0).fill('schied');
      await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
      await page.locator('.station-picker input').nth(1).fill('ut');
      await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
      await page.locator('button[type=submit]').click();
      await expect(page.locator('.bet-list')).toBeVisible();
      await fits(page, 'results');

      await page.locator('.bet-list a').first().click();
      await expect(page.locator('.legs')).toBeVisible();
      await fits(page, 'option');
      const live = await page.locator('.bottom-actions a').first().getAttribute('href');

      await page.locator('.leg-links a').first().click();
      await expect(page.locator('.breakdown')).toBeVisible();
      await fits(page, 'transfer detail');

      await go(page, '#/favourites');
      await expect(page.getByText(LONG_NAME).first()).toBeVisible();
      await fits(page, 'favourites');
      await go(page, '#/');
      await expect(page.locator('.favourite-list')).toBeVisible();
      await fits(page, 'search with a favourite');

      for (const route of ['history', 'profiles', 'settings']) {
        await go(page, `#/${route}`);
        await expect(page.locator('h2').first()).toBeVisible();
        await fits(page, route);
      }

      await go(page, live ?? '#/');
      await expect(page.getByTestId('verdict')).toBeVisible();
      await expect(page.getByTestId('platform')).toBeVisible();
      await fits(page, 'live mode');
    });
  });
}

test.describe('130 % text, nl-NL', () => {
  test.use({ locale: 'nl-NL' });

  test('the navigation links do not run into each other', async ({ page }) => {
    await page.clock.setFixedTime(SAMPLE_NOW * 1000);
    await fakeServer(page);
    await page.goto('/');
    await expect(page.locator('#search-title')).toBeVisible();
    await textSize(page, 130);
    await expect(page.locator('.bottom-nav a')).toHaveCount(5);
    await fits(page, 'search');
  });
});
