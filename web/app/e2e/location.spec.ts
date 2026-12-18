// "Use my location": with the position allowed, the nearest stop is chosen on the phone, the
// nearest train station is offered next to it, and no request carries the position; with it
// refused, the field says so.
import { expect, test } from '@playwright/test';
import { appReady, fakeServer, SAMPLE_NOW } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

/**
 * Beside Schiedam Centrum (and beside the RET "Onbekend" area the server flags); the bus stop
 * Schiedam, Broersvest is nearer still.
 */
const HERE = { latitude: 51.9215, longitude: 4.40895 };

test('allowed: the nearest stop and station, and the position stays on the phone', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation(HERE);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  await fakeServer(page);
  // Every request in full: method, address with its query, every header, and the body.
  const sent: string[] = [];
  page.on('request', (r) => {
    sent.push(`${r.method()} ${r.url()} ${JSON.stringify(r.headers())} ${r.postData() ?? ''}`);
  });
  await page.goto('/');
  await appReady(page);
  await page.getByLabel('From', { exact: true }).click();
  await page.getByRole('option', { name: 'Use my location' }).click();
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('Schiedam, Broersvest');
  await expect(page.getByText(/^Nearest stop: Schiedam, Broersvest, \d+ m away\.$/)).toBeVisible();
  await page
    .getByRole('button', { name: /^Use the nearest train station: Schiedam Centrum/ })
    .click();
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('Schiedam Centrum');
  await expect(page.getByText(/^Nearest station: Schiedam Centrum, \d+ m away\.$/)).toBeVisible();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
  const POSITION = /51\.92|4\.40|latitude|longitude/;
  expect(sent.length).toBeGreaterThan(3);
  expect(sent.filter((r) => POSITION.test(r))).toEqual([]);
  // Nor is it kept on the phone: not in IndexedDB, not in Cache Storage.
  const stored = await page.evaluate(
    () =>
      new Promise<string>((resolve) => {
        const open = indexedDB.open('sprinter');
        open.onsuccess = () => {
          const tx = open.result.transaction('kv');
          const keys = tx.objectStore('kv').getAllKeys();
          const values = tx.objectStore('kv').getAll();
          tx.oncomplete = () => {
            resolve(JSON.stringify([keys.result, values.result]));
            open.result.close();
          };
        };
      }),
  );
  expect(stored).toContain('recentStations');
  expect(stored).not.toMatch(POSITION);
  const cached = await page.evaluate(async () => {
    const out: string[] = [];
    for (const name of await caches.keys()) {
      for (const req of await (await caches.open(name)).keys()) {
        out.push(req.url);
      }
    }
    return out.join(' ');
  });
  expect(cached).not.toMatch(POSITION);
});

test('refused: the field says so and stays empty', async ({ page, context }) => {
  await context.clearPermissions();
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await page.getByLabel('From', { exact: true }).click();
  await page.getByRole('option', { name: 'Use my location' }).click();
  await expect(page.getByRole('alert')).toContainText('Sprinter may not use your location.');
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('');
});
