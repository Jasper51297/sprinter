// Accessibility in a real browser: an automated scan (axe-core) of the main screens finds no
// serious or critical violation, in the light theme and in the dark one the phone asks for.
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import { appReady, fakeServer, SAMPLE_NOW, searchSchiedamToUtrecht } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

async function scan(page: Page, where: string): Promise<void> {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  const bad = result.violations
    .filter((v) => v.impact === 'serious' || v.impact === 'critical')
    .map(
      (v) =>
        `${where}: ${v.id} (${v.impact}) at ${v.nodes.map((n) => n.target.join(' ')).join(', ')}`,
    );
  expect(bad).toEqual([]);
}

async function scanScreens(page: Page): Promise<void> {
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  server.favourites = [
    { fromId: 'stoparea:17964', toId: 'stoparea:17843', label: 'Work', available: true },
  ];
  await page.goto('/');
  await appReady(page);
  await scan(page, 'search');
  await page.getByRole('group', { name: 'When' }).getByText('Today').click();
  await scan(page, 'search with a time');
  await searchSchiedamToUtrecht(page);
  await scan(page, 'results');
  await page.getByRole('region', { name: 'Sprinter bets' }).getByRole('link').first().click();
  await expect(page.getByRole('link', { name: 'Transfer details' }).first()).toBeVisible();
  await scan(page, 'itinerary');
  await page.getByRole('link', { name: 'Transfer details' }).first().click();
  await expect(page.getByRole('heading', { name: 'Where the time goes' })).toBeVisible();
  await scan(page, 'transfer detail');
  await page
    .getByRole('navigation', { name: 'Main' })
    .getByRole('link', { name: 'Search' })
    .click();
  await page.getByRole('link', { name: 'Edit favourites' }).click();
  await expect(page.getByRole('heading', { name: 'Favourites', level: 2 })).toBeVisible();
  await scan(page, 'favourites');
  for (const name of ['History', 'Profiles', 'Settings']) {
    await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name }).click();
    await expect(page.getByRole('heading', { name, level: 2 })).toBeVisible();
    await scan(page, name);
  }
}

test.describe('light theme', () => {
  test.use({ colorScheme: 'light' });

  test('the main screens pass the scan', async ({ page }) => {
    await scanScreens(page);
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe('rgb(255, 255, 255)');
  });

  test('the sign-in screen passes the scan', async ({ page }) => {
    await fakeServer(page, SAMPLE_NOW, { signedIn: false });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
    await scan(page, 'sign-in');
  });
});

test.describe('dark theme', () => {
  test.use({ colorScheme: 'dark' });

  test('follows the phone and the main screens pass the scan', async ({ page }) => {
    await scanScreens(page);
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe('rgb(0, 0, 0)');
  });
});
