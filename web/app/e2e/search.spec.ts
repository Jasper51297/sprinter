// A search planned by the (stand-in) server: the app sends the question, shows the answer.
import type { SearchRequest } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  expectCleanRequests,
  fakeServer,
  SAMPLE_NOW,
  searchSchiedamToUtrecht,
  watchCsp,
  BEST_BET,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

test('a search goes to the server and shows official options apart from bets', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await expect(page.getByText('Timetable on your server: Mon 14 Dec – Tue 15 Dec.')).toBeVisible();
  await expect(page.getByText(/^Timetable: 3 h old · Delays: 7 days old/)).toBeVisible();
  await searchSchiedamToUtrecht(page);

  const search = server.requests.find((r) => r.path === '/api/search');
  expect(search?.method).toBe('POST');
  const body = search?.body as SearchRequest;
  expect(body).toMatchObject({
    from: 'stoparea:17964',
    to: 'stoparea:17843',
    departAfter: SAMPLE_NOW,
    windowS: 3600,
    maxTransfers: 3,
  });
  expect(body.profileId).toBe('running');
  // Nothing about the journey in any URL.
  for (const r of server.requests) {
    expect(r.path).not.toMatch(/stoparea|17964|17843/);
  }

  await expect(
    page.getByRole('heading', { name: 'Schiedam Centrum → Utrecht Centraal' }),
  ).toBeVisible();
  const official = page.getByRole('region', { name: 'Official-style options' });
  await expect(official.getByRole('link')).toHaveCount(11);
  const bets = page.getByRole('region', { name: 'Sprinter bets' });
  await expect(bets.getByRole('article')).toHaveCount(4);
  await expect(
    bets.getByRole('article').getByText('Sprinter estimate — not NS information'),
  ).toHaveCount(4);
  await expect(bets.getByRole('article').nth(BEST_BET)).toContainText('79 % chance (medium)');
  await expect(bets.getByRole('article').nth(BEST_BET)).toContainText(
    'Saves 15 min if you make it',
  );
  await expect(page.getByTestId('realtime-note')).toHaveText(
    'Planned times only (live data unavailable): delays, cancellations and platform changes are not included.',
  );
  expectCleanRequests(server.requests);
  expect(csp).toEqual([]);
});
