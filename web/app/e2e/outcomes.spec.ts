// An outcome logged after a transfer is stored on the server and shown in History.
import type { StoredOutcome } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  BEST_BET,
  appReady,
  fakeServer,
  SAMPLE_NOW,
  searchSchiedamToUtrecht,
  watchCsp,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

test('log an outcome in two taps and see it in History', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await searchSchiedamToUtrecht(page);
  await page
    .getByRole('region', { name: 'Sprinter bets' })
    .getByRole('article')
    .nth(BEST_BET)
    .click();
  await page.getByRole('link', { name: 'Transfer details' }).click();
  await expect(page.getByRole('heading', { name: 'Change at Rotterdam Centraal' })).toBeVisible();

  await page.getByRole('button', { name: 'Log outcome' }).click();
  await page.getByRole('button', { name: 'Just made it' }).click();
  await expect(page.getByText('Logged: Just made it.')).toBeVisible();
  await page.getByLabel('Seconds to spare? (optional)').fill('6');
  await page.getByRole('button', { name: 'Save seconds' }).click();
  await expect(page.getByText('Saved: 6 s.')).toBeVisible();

  const logged = server.requests.find((r) => r.method === 'POST' && r.path === '/api/outcomes');
  const stored = logged?.body as StoredOutcome;
  expect(stored.record.id).toMatch(/^[A-Za-z0-9_-]{1,64}$/);
  expect(stored.record.transfer.complex_id).toBe('stoparea:17894');
  expect(stored.display?.station).toBe('Rotterdam Centraal');
  expect(server.requests.some((r) => r.method === 'PATCH')).toBe(true);

  await page.getByRole('link', { name: 'History' }).click();
  await expect(page.getByText('Just made it (6 s)')).toBeVisible();
  await expect(page.getByText('Rotterdam Centraal: platform 6 → platform 14')).toBeVisible();
  expect(csp).toEqual([]);
});
