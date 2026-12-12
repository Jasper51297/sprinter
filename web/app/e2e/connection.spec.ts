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

test('offline: the shell opens from the service worker, but no API answer was ever cached', async ({
  page,
  context,
}) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  // Routed on the context, so requests that pass through the service worker get answers too.
  const server = await fakeServer(context);
  await page.goto('/');
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });
  // The service worker controls the page from the next load on.
  await page.reload();
  expect(await page.evaluate(() => navigator.serviceWorker.controller !== null)).toBe(true);

  // Real 200 JSON answers from /api pass the service worker: status, stations, a search.
  await enterToken(page);
  await expect(page.getByText(/^Timetable: 3 h old/)).toBeVisible();
  await searchSchiedamToUtrecht(page);
  const answered = server.requests.map((r) => `${r.method} ${r.path}`);
  expect(answered).toEqual(
    expect.arrayContaining(['GET /api/status', 'GET /api/station-options', 'POST /api/search']),
  );
  const cachedApi = await page.evaluate(async () => {
    const urls: string[] = [];
    for (const name of await caches.keys()) {
      for (const request of await (await caches.open(name)).keys()) {
        urls.push(request.url);
      }
    }
    return { total: urls.length, api: urls.filter((u) => new URL(u).pathname.startsWith('/api/')) };
  });
  expect(cachedApi.total).toBeGreaterThan(0); // the shell is precached
  expect(cachedApi.api).toEqual([]);

  // Offline: the shell still opens, and the API answers seen before are not served again.
  await context.unroute('**/api/**');
  await context.setOffline(true);
  await page.goto('/#/');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Plan a journey' })).toBeVisible();
  await expect(page.getByTestId('connection')).toHaveText(
    'Offline: Sprinter needs a connection to your server.',
  );
  await expect(page.getByRole('alert')).toHaveText(
    'Offline: Sprinter needs a connection to your server.',
  );
  await expect(page.getByText(/^Timetable: 3 h old/)).toHaveCount(0);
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
