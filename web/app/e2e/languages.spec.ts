// The app in the phone's language: Dutch on a Dutch phone, English otherwise, and the choice in
// Settings applied at once and kept on the phone across a reload.
import { expect, test, type Page } from '@playwright/test';
import {
  BEST_BET,
  appReady,
  expectCleanRequests,
  fakeServer,
  SAMPLE_NOW,
  watchCsp,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

/** The language kept on the phone (IndexedDB `sprinter`, store `kv`, key `language`). */
function storedLanguage(page: Page): Promise<unknown> {
  return page.evaluate(
    () =>
      new Promise((resolve) => {
        const open = indexedDB.open('sprinter');
        open.onsuccess = () => {
          const get = open.result.transaction('kv').objectStore('kv').get('language');
          get.onsuccess = () => {
            resolve(get.result ?? null);
            open.result.close();
          };
        };
      }),
  );
}

test.describe('a Dutch phone', () => {
  test.use({ locale: 'nl-NL' });

  test('shows Dutch, searches in Dutch, and Settings switches to English', async ({ page }) => {
    const csp = watchCsp(page);
    await page.clock.setFixedTime(SAMPLE_NOW * 1000);
    const server = await fakeServer(page);
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Reis plannen' })).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'nl');
    await expect(
      page.getByText('Dienstregeling op je server: ma 14 dec – di 15 dec.'),
    ).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Hoofdmenu' })).toBeVisible();

    await page.getByLabel('Van', { exact: true }).fill('schied');
    await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
    await page.getByLabel('Naar', { exact: true }).fill('ut');
    await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
    await page.getByRole('button', { name: 'Zoeken' }).click();
    await expect(page.getByRole('heading', { name: 'Sprinter-gokken' })).toBeVisible();
    const bets = page.getByRole('region', { name: 'Sprinter-gokken' });
    await expect(bets.getByRole('article').nth(BEST_BET)).toContainText('79% kans');
    await expect(
      bets.getByRole('article').getByText('Schatting van Sprinter — geen NS-informatie'),
    ).toHaveCount(4);

    await page.getByRole('link', { name: 'Instellingen' }).click();
    await page.getByRole('radio', { name: 'English' }).check();
    await expect(page.getByRole('link', { name: 'Settings' })).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect.poll(() => storedLanguage(page)).toBe('en');
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();
    await expect(page.getByRole('radio', { name: 'English' })).toBeChecked();
    expectCleanRequests(server.requests);
    expect(csp).toEqual([]);
  });
});

test.describe('an English phone', () => {
  test.use({ locale: 'en-US' });

  test('shows English, and Settings switches to Dutch for good', async ({ page }) => {
    await page.clock.setFixedTime(SAMPLE_NOW * 1000);
    await fakeServer(page);
    await page.goto('/');
    await appReady(page);
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await page.getByRole('link', { name: 'Settings' }).click();
    await expect(page.getByRole('radio', { name: 'Automatic (English)' })).toBeChecked();
    await page.getByRole('radio', { name: 'Nederlands' }).check();
    await expect(page.getByRole('heading', { name: 'Instellingen' })).toBeVisible();
    await expect.poll(() => storedLanguage(page)).toBe('nl');
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Instellingen' })).toBeVisible();
    await page.getByRole('radio', { name: /Automatisch/ }).check();
    await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();
  });
});
