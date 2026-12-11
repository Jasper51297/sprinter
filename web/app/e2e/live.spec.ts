import type { LiveRequest, LiveResponse } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import { searchSchiedamToAmsterdam, watchCsp } from './helpers.ts';

// page.route does not see requests that a service worker handles: keep it out of this test.
test.use({ serviceWorkers: 'block' });

const TOKEN = 'e2e-device-token-0123456789';
// Friday 11 Dec 2026, 14:00 Amsterdam. The demo plan: IC 2811 arrives Utrecht 14:26 on 18,
// IC 3511 leaves 14:28 from 19 (2 minutes; Sprinter needs 55 s for a brisk traveller).
const T0 = Date.UTC(2026, 11, 11, 13, 0, 0) / 1000;
const ARRIVE = T0 + 26 * 60;
const DEPART = T0 + 28 * 60;

function stop(extra: Partial<LiveResponse['trains'][number]['stops'][number]>) {
  return {
    station_code: 'ut',
    planned_arrival: null,
    actual_arrival: null,
    planned_departure: null,
    actual_departure: null,
    planned_platform: null,
    actual_platform: null,
    cancelled: false,
    ...extra,
  };
}

test('live mode: GO, then NO-GO with the fallback, then STALE', async ({ page }) => {
  const csp = watchCsp(page);
  let mode: 'on-time' | 'late' | 'down' = 'on-time';
  let pageNow = T0;
  const bodies: LiveRequest[] = [];

  await page.route('**/api/live', async (route) => {
    const req = route.request();
    expect(req.method()).toBe('POST');
    expect(req.headers()['authorization']).toBe(`Bearer ${TOKEN}`);
    bodies.push(req.postDataJSON() as LiveRequest);
    if (mode === 'down') {
      await route.abort('internetdisconnected');
      return;
    }
    const delay = mode === 'late' ? 120 : 0;
    const body: LiveResponse = {
      trains: [
        {
          train_number: '2811',
          service_date: '20261211',
          fetched_at: pageNow,
          source: 'ns',
          stops: [stop({ planned_arrival: ARRIVE, actual_arrival: ARRIVE + delay })],
        },
        {
          train_number: '3511',
          service_date: '20261211',
          fetched_at: pageNow,
          source: 'ns',
          stops: [
            stop({ planned_departure: DEPART, actual_departure: DEPART, planned_platform: '19' }),
          ],
        },
      ],
    };
    await route.fulfill({ json: body });
  });

  await page.clock.install({ time: (T0 - 10) * 1000 });
  await page.goto('/');
  await page.clock.pauseAt(T0 * 1000);

  // Device token, entered once in Settings.
  await page.getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('textbox', { name: 'Device token' }).fill(TOKEN);
  await page.getByRole('button', { name: 'Save token' }).click();
  await expect(page.getByText('A device token is saved.')).toBeVisible();

  await page.getByRole('link', { name: 'Search' }).click();
  await searchSchiedamToAmsterdam(page);
  await page.getByRole('region', { name: 'Sprinter bets' }).getByRole('article').first().click();
  await page.getByRole('link', { name: /Go live/ }).click();

  const verdict = page.getByTestId('verdict');
  await expect(verdict).toHaveText('GO');
  await expect(page.getByTestId('platform')).toHaveText('19');
  await expect(page.getByTestId('countdown')).toHaveText('27:40');
  expect(bodies[0]).toEqual({ service_date: '20261211', train_numbers: ['2811', '3511'] });

  // The inbound train is now 2 minutes late: no time left to change.
  mode = 'late';
  pageNow = T0 + 15;
  await page.clock.runFor(15_000);
  await expect(verdict).toHaveText('NO-GO');
  await expect(page.getByTestId('fallback')).toHaveText('3513 at 14:35, arriving 15:04 (+9 min)');

  // The server becomes unreachable: after 60 s without fresh data the answer is STALE.
  mode = 'down';
  await page.clock.runFor(61_000);
  await expect(verdict).toHaveText('STALE');
  await expect(page.getByTestId('age')).toContainText('Cannot reach the server.');
  expect(csp).toEqual([]);
});
