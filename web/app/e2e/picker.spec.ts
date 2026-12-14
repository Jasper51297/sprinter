// The time picker: "Now" sends the exact time; a day and a time in 5-minute steps, starting at
// the next mark, send that Amsterdam time.
import type { SearchRequest } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import { appReady, fakeServer, SAMPLE_NOW } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

/** Monday 14 December 2026 is winter time: Amsterdam is UTC+1. */
const amsterdam = (day: number, hour: number, minute: number): number =>
  Date.UTC(2026, 11, day, hour - 1, minute) / 1000;

test('a day and a time in 5-minute steps go to the server as Amsterdam time', async ({ page }) => {
  await page.clock.setFixedTime((SAMPLE_NOW + 77) * 1000); // 07:56:17
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  const when = page.getByRole('group', { name: 'When' });
  await expect(when.getByRole('radio', { name: 'Now' })).toBeChecked();
  await expect(page.getByLabel('Hour')).toHaveCount(0);

  await when.getByText('Tomorrow').click();
  const hour = page.getByLabel('Hour');
  const minute = page.getByLabel('Minute');
  await expect(hour).toHaveValue('8'); // the next 5-minute mark: 08:00
  await expect(minute).toHaveValue('0');
  await expect(minute.locator('option')).toHaveText([
    '00',
    '05',
    '10',
    '15',
    '20',
    '25',
    '30',
    '35',
    '40',
    '45',
    '50',
    '55',
  ]);
  await hour.selectOption('9');
  await minute.selectOption('35');

  await page.getByLabel('From', { exact: true }).fill('schiedm');
  await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To', { exact: true }).fill('utrecht c');
  await page
    .getByRole('option', { name: /Utrecht Centraal/ })
    .first()
    .click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
  const search = server.requests.find((r) => r.path === '/api/search');
  expect((search?.body as SearchRequest).departAfter).toBe(amsterdam(15, 9, 35));

  // "Now" again: the exact time, not a mark.
  await page.getByRole('link', { name: 'Search' }).click();
  await page.getByRole('group', { name: 'When' }).getByText('Now').click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
  const again = server.requests.filter((r) => r.path === '/api/search')[1];
  expect((again?.body as SearchRequest).departAfter).toBe(SAMPLE_NOW + 77);
});
