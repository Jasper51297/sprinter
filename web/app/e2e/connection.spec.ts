// Sprinter needs its server: no token, no connection, offline.
import { expect, test } from '@playwright/test';
import {
  enterToken,
  fakeServer,
  SAMPLE_NOW,
  searchSchiedamToUtrecht,
  watchCsp,
} from './helpers.ts';

test.describe('with the fake server', () => {
  test.use({ serviceWorkers: 'block' });

  test('without a device token: a prompt for it, no demo, and nothing sent', async ({ page }) => {
    const csp = watchCsp(page);
    const api: string[] = [];
    page.on('request', (r) => {
      if (new URL(r.url()).pathname.startsWith('/api/')) {
        api.push(r.url());
      }
    });
    await page.goto('/');
    await expect(
      page.getByRole('heading', { name: 'Connect to your Sprinter server' }),
    ).toBeVisible();
    await expect(page.getByTestId('connection')).toHaveText(
      'Not connected: enter your device token in Settings.',
    );
    await expect(page.getByRole('link', { name: 'Enter device token' })).toBeVisible();
    await expect(page.getByText(/demo/i)).toHaveCount(0);
    await page.getByRole('link', { name: 'History' }).click();
    await expect(page.getByRole('link', { name: 'Enter device token' })).toBeVisible();
    expect(api).toEqual([]);
    expect(csp).toEqual([]);
  });

  test('no connection to the server: said plainly, and Try again works', async ({ page }) => {
    await page.clock.setFixedTime(SAMPLE_NOW * 1000);
    await page.route('**/api/**', (route) => route.abort('connectionrefused'));
    await page.goto('/');
    await enterToken(page);
    await expect(page.getByTestId('connection')).toHaveText(
      'No connection to your Sprinter server.',
    );
    await expect(page.getByRole('alert')).toHaveText('No connection to your Sprinter server.');

    await page.unroute('**/api/**');
    await fakeServer(page);
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(page.getByText(/^Timetable: 3 h old/)).toBeVisible();
    await searchSchiedamToUtrecht(page);
  });
});

test('offline: the app shell opens from the service worker and says it needs the server', async ({
  page,
  context,
}) => {
  const csp = watchCsp(page);
  await page.goto('/');
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  await enterToken(page); // the preview server has no API: any answer is an error, never data

  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Plan a journey' })).toBeVisible();
  await expect(page.getByTestId('connection')).toHaveText(
    'Offline: Sprinter needs a connection to your server.',
  );
  // API answers are never cached: nothing to plan with offline.
  await expect(page.getByRole('alert')).toHaveText(
    'Offline: Sprinter needs a connection to your server.',
  );
  expect(csp).toEqual([]);
});

test('the web app manifest is installable', async ({ request }) => {
  const res = await request.get('/manifest.webmanifest');
  expect(res.ok()).toBe(true);
  const manifest = (await res.json()) as { display: string; icons: { sizes: string }[] };
  expect(manifest.display).toBe('standalone');
  expect(manifest.icons.map((i) => i.sizes)).toEqual(
    expect.arrayContaining(['192x192', '512x512']),
  );
});
