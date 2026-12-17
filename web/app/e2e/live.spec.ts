import type { LiveRequest, LiveResponse } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  fakeServer,
  SAMPLE,
  searchSchiedamToUtrecht,
  COOKIE,
  SESSION,
  watchCsp,
  BEST_BET,
} from './helpers.ts';

// page.route does not see requests that a service worker handles: keep it out of this test.
test.use({ serviceWorkers: 'block' });

// The sample's best bet: Sprinter 5019 arrives at Rotterdam Centraal 09:03 on platform 6,
// Intercity 28531 leaves 09:05 from 14 (2 minutes; Sprinter needs 59 s at Running pace).
const [inbound, , onward] = SAMPLE.result.aggressive[BEST_BET]?.legs ?? [];
const ARRIVE = inbound?.kind === 'ride' ? inbound.arrival : 0;
const DEPART = onward?.kind === 'ride' ? onward.departure : 0;
const T0 = ARRIVE - 120;

function stop(extra: Partial<LiveResponse['trains'][number]['stops'][number]>) {
  return {
    station_code: 'rtd',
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

  await fakeServer(page, T0);
  await page.route('**/api/live', async (route) => {
    const req = route.request();
    expect(req.method()).toBe('POST');
    const headers = await req.allHeaders();
    expect(headers['authorization']).toBeUndefined();
    expect(headers['content-type']).toBe('application/json');
    expect(headers['cookie']).toContain(`${COOKIE}=${SESSION}`);
    bodies.push(req.postDataJSON() as LiveRequest);
    if (mode === 'down') {
      await route.abort('internetdisconnected');
      return;
    }
    const delay = mode === 'late' ? 120 : 0;
    const body: LiveResponse = {
      trains: [
        {
          train_number: '5019',
          service_date: '20261214',
          fetched_at: pageNow,
          source: 'ns',
          stops: [stop({ planned_arrival: ARRIVE, actual_arrival: ARRIVE + delay })],
        },
        {
          train_number: '28531',
          service_date: '20261214',
          fetched_at: pageNow,
          source: 'ns',
          stops: [
            stop({ planned_departure: DEPART, actual_departure: DEPART, planned_platform: '14' }),
          ],
        },
      ],
    };
    await route.fulfill({ json: body });
  });

  await page.clock.install({ time: (T0 - 10) * 1000 });
  await page.goto('/');
  await page.clock.pauseAt(T0 * 1000);

  await appReady(page);
  await searchSchiedamToUtrecht(page);
  await page
    .getByRole('region', { name: 'Sprinter bets' })
    .getByRole('article')
    .nth(BEST_BET)
    .click();
  await page.getByRole('link', { name: /Go live/ }).click();

  const verdict = page.getByTestId('verdict');
  await expect(verdict).toHaveText('GO');
  await expect(page.getByTestId('platform')).toHaveText('14');
  await expect(page.getByTestId('countdown')).toHaveText('3:40');
  expect(bodies[0]).toEqual({ service_date: '20261214', train_numbers: ['5019', '28531'] });

  // The inbound train is now 2 minutes late: no time left to change.
  mode = 'late';
  pageNow = T0 + 15;
  await page.clock.runFor(15_000);
  await expect(verdict).toHaveText('NO-GO');
  await expect(page.getByTestId('fallback')).toHaveText('2531 at 09:20, arriving 09:57 (+15 min)');

  // The server becomes unreachable: after 60 s without fresh data the answer is STALE.
  mode = 'down';
  await page.clock.runFor(61_000);
  await expect(verdict).toHaveText('STALE');
  await expect(page.getByTestId('age')).toContainText('No connection to your Sprinter server.');
  expect(csp).toEqual([]);
});
