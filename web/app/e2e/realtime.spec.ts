// The real engine in the worker, on the small contract-sample timetable served by mocked API
// routes, with the realtime overlay applied to searches.
import { readFileSync } from 'node:fs';
import type { RealtimeOverlay, SnapshotManifest } from '@sprinter/contracts';
import { expect, test, type Page, type Request } from '@playwright/test';
import { watchCsp } from './helpers.ts';

// page.route does not see requests that a service worker handles: keep it out of this test.
test.use({ serviceWorkers: 'block' });

const TOKEN = 'e2e-device-token-0123456789';
const SAMPLE = new URL('../../../data/fixtures/snapshots/contract-sample/', import.meta.url);
const manifestText = readFileSync(new URL('manifest.json', SAMPLE), 'utf8');
const manifest = JSON.parse(manifestText) as SnapshotManifest;
// Friday 11 Dec 2026, 14:00 Amsterdam. IC 3570: Utrecht Centraal 14:34 → Amsterdam Centraal 15:00.
const T0 = Date.UTC(2026, 11, 11, 13, 0, 0) / 1000;

/** IC 3570 five minutes late into Amsterdam; published 20 s before the search. */
const DELAYED: RealtimeOverlay = {
  format_version: 1,
  as_of: T0 - 20,
  snapshot_id: manifest.snapshot_id,
  sources: [{ name: 'KV7', feed_timestamp: T0 - 25, fetched_at: T0 - 22 }],
  trips: [
    {
      trip_id: 'T_IC3570@20261211',
      cancelled: false,
      stops: [
        {
          seq: 2,
          arrival_delay_s: 300,
          departure_delay_s: null,
          actual_platform_code: null,
          skipped: false,
        },
      ],
    },
  ],
};

/** The device token as committed to the app's IndexedDB (`kv` store), read from the page. */
function storedToken(page: Page): Promise<unknown> {
  return page.evaluate(
    () =>
      new Promise<unknown>((resolve) => {
        const open = indexedDB.open('sprinter');
        open.onerror = () => resolve(null);
        open.onsuccess = () => {
          const get = open.result
            .transaction('kv', 'readonly')
            .objectStore('kv')
            .get('deviceToken');
          get.onsuccess = () => resolve(get.result);
          get.onerror = () => resolve(null);
        };
      }),
  );
}

/** The server: the sample snapshot, no station maps, no delay model; the overlay is switchable. */
async function serveApi(page: Page, overlay: () => RealtimeOverlay | null): Promise<Request[]> {
  const overlayRequests: Request[] = [];
  const authorised = (req: Request) => req.headers()['authorization'] === `Bearer ${TOKEN}`;
  await page.route('**/api/**', async (route) => {
    const req = route.request();
    if (!authorised(req)) {
      await route.fulfill({ status: 401, json: { detail: 'unauthorised' } });
      return;
    }
    const path = new URL(req.url()).pathname;
    const file = manifest.files.find(
      (f) => path === `/api/snapshot/${manifest.snapshot_id}/${f.file}`,
    );
    if (path === '/api/snapshot/manifest') {
      await route.fulfill({ body: manifestText, contentType: 'application/json' });
    } else if (file !== undefined) {
      await route.fulfill({ body: readFileSync(new URL(file.file, SAMPLE)) });
    } else if (path === '/api/stations') {
      await route.fulfill({ json: [] });
    } else if (path === '/api/overlay') {
      overlayRequests.push(req);
      const body = overlay();
      await route.fulfill(
        body === null
          ? { status: 503, json: { detail: 'no realtime overlay yet' } }
          : { json: body, headers: { ETag: `"${body.as_of}"` } },
      );
    } else {
      await route.fulfill({ status: 503, json: { detail: 'no delay model yet' } });
    }
  });
  return overlayRequests;
}

test('searches apply the realtime overlay: a delayed train, then planned times when it is gone', async ({
  page,
}) => {
  const csp = watchCsp(page);
  let overlay: RealtimeOverlay | null = DELAYED;
  const overlayRequests = await serveApi(page, () => overlay);
  await page.clock.setFixedTime(T0 * 1000);
  await page.goto('/');

  // Device token, entered once in Settings; the worker reads it when the app starts.
  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('textbox', { name: 'Device token' }).fill(TOKEN);
  await page.getByRole('button', { name: 'Save token' }).click();
  await expect(page.getByText('A device token is saved.')).toBeVisible();
  // Reload only once IndexedDB has committed it (a read sees committed data only).
  await expect.poll(() => storedToken(page)).toBe(TOKEN);
  await page.reload();
  await expect(page.getByText(/^Timetable:/)).toBeVisible(); // the real engine, no demo banner
  const liveStatus = page.getByTestId('live-status');
  await expect(liveStatus).toHaveText('Live: not checked yet');

  await page.getByRole('link', { name: 'Search' }).click();
  await page.getByLabel('From').fill('utrecht');
  await page.getByRole('button', { name: /Utrecht Centraal/ }).click();
  await page.getByLabel('To').fill('asd');
  await page.getByRole('button', { name: /Amsterdam Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();

  const official = page.getByRole('region', { name: 'Official-style options' });
  await expect(official.getByRole('link')).toHaveCount(1);
  await expect(official.getByRole('link')).toContainText('14:34 → 15:05'); // planned 15:00
  await expect(liveStatus).toHaveText('Live: 20 s old');
  await expect(page.getByTestId('realtime-note')).toContainText('Live delays applied');

  // The request is the whole overlay: a GET without parameters, nothing about the journey.
  expect(overlayRequests.map((r) => [r.method(), new URL(r.url()).search, r.postData()])).toEqual([
    ['GET', '', null],
  ]);

  // The overlay disappears (503) and the held one is more than 10 minutes old: planned times.
  overlay = null;
  await page.clock.setFixedTime((T0 + 11 * 60) * 1000);
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(official.getByRole('link')).toContainText('14:34 → 15:00');
  await expect(liveStatus).toHaveText('Planned times only (live data unavailable)');
  await expect(page.getByTestId('realtime-note')).toHaveText(
    'Planned times only (live data unavailable): delays, cancellations and platform changes ' +
      'are not included.',
  );
  // The refresh revalidated what it held (If-None-Match) before giving up on it.
  expect(overlayRequests.map((r) => r.headers()['if-none-match'] ?? null)).toEqual([
    null,
    `"${DELAYED.as_of}"`,
  ]);
  expect(csp).toEqual([]);
});
