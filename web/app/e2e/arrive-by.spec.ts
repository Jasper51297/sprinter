// Arriving by a time: the request carries arriveBy (no departAfter), and the results say how
// much later you leave and how late you arrive if you miss the change.
import type { SearchRequest } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  expectCleanRequests,
  fakeServer,
  SAMPLE_ARRIVE_BY,
  SAMPLE_NOW,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

test('an arrive-by search shows later departures and the lateness if missed', async ({ page }) => {
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await page.getByRole('radiogroup', { name: 'Leave or arrive' }).getByText('Arrive by').click();
  await expect(page.getByRole('radiogroup', { name: 'Day' }).getByText('Now')).toHaveCount(0);
  await page.getByLabel('Hour').selectOption('9');
  await page.getByLabel('Minute').selectOption('0');
  await page.getByLabel('From', { exact: true }).fill('schied');
  await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();

  const body = server.requests.find((r) => r.path === '/api/search')?.body as SearchRequest;
  expect(body.arriveBy).toBe(SAMPLE_ARRIVE_BY.deadline);
  expect(body).not.toHaveProperty('departAfter');
  expect(body.windowS).toBe(10800);

  await expect(page.getByText(/^Arrive by 14 Dec 09:00 · profile Running/)).toBeVisible();
  const official = page.getByRole('region', { name: 'Official-style options' });
  await expect(official.getByRole('link')).toHaveCount(2);
  const bet = page.getByRole('region', { name: 'Sprinter bets' }).getByRole('article').first();
  await expect(bet).toContainText('08:14 → 08:57');
  await expect(bet).toContainText('Leave 4 min later if you make it');
  await expect(bet).toContainText('You arrive 12 min late');
  await expect(bet).toContainText('Sprinter estimate — not NS information');
  expectCleanRequests(server.requests);
});
