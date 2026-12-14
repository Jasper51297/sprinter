// Accessibility in a real browser: an automated scan (axe-core) of the main screens finds no
// serious or critical violation, in the light theme and in the dark one the phone asks for, in
// English and in Dutch (live mode, the account screen and the privacy notice included).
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
  expect.soft(bad).toEqual([]);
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

test.describe('Dutch, dark theme', () => {
  test.use({ colorScheme: 'dark', locale: 'nl-NL' });

  test('search, results, live mode, account, privacy, settings and favourites pass', async ({
    page,
  }) => {
    await page.clock.setFixedTime(SAMPLE_NOW * 1000);
    const server = await fakeServer(page);
    server.favourites = [
      { fromId: 'stoparea:17964', toId: 'stoparea:17843', label: 'Werk', available: true },
    ];
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Reis plannen' })).toBeVisible();
    await page.getByLabel('Van', { exact: true }).click();
    await expect(page.getByRole('listbox').first()).toBeVisible();
    await scan(page, 'search, station list open');
    await page.getByLabel('Van', { exact: true }).fill('schied');
    await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
    await page.getByLabel('Naar', { exact: true }).fill('ut');
    await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
    await page.getByRole('button', { name: 'Zoeken' }).click();
    await expect(page.getByRole('heading', { name: 'Sprinter-gokken' })).toBeVisible();
    await scan(page, 'results');
    await page.getByRole('region', { name: 'Sprinter-gokken' }).getByRole('link').first().click();
    await page.getByRole('link', { name: 'Live-modus' }).first().click();
    await expect(page.getByTestId('verdict')).toBeVisible();
    await scan(page, 'live mode');
    for (const [route, heading] of [
      ['account', 'Account'],
      ['privacy', 'Privacyverklaring'],
      ['settings', 'Instellingen'],
      ['favourites', 'Favorieten'],
    ] as const) {
      await page.evaluate((h) => {
        window.location.hash = h;
      }, `#/${route}`);
      await expect(page.getByRole('heading', { name: heading, level: 2 })).toBeVisible();
      await scan(page, route);
    }
  });

  test('the sign-in screen passes', async ({ page }) => {
    await fakeServer(page, SAMPLE_NOW, { signedIn: false });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Inloggen' })).toBeVisible();
    await scan(page, 'sign-in');
  });
});
