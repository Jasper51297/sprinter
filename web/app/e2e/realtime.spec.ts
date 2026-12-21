// Realtime in a result: the server says whether it applied its live data, and how old it was.
import type { SearchRequest } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  fakeServer,
  sampleFor,
  SAMPLE_NOW,
  searchSchiedamToUtrecht,
  watchCsp,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

test('a result says the server applied live delays, and Refresh asks again', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  // First answer: live data 20 s old, IC 3229 five minutes late into Utrecht.
  server.search = (request: SearchRequest) => {
    const view = sampleFor(request);
    const [first, ...rest] = view.result.baseline;
    const late = first === undefined ? [] : [{ ...first, arrival: first.arrival + 300 }];
    return {
      ...view,
      result: { ...view.result, baseline: [...late, ...rest] },
      realtime: { kind: 'live', asOf: SAMPLE_NOW - 20, ageS: 20, notRefreshed: null },
    };
  };
  await page.goto('/');
  await appReady(page);
  await searchSchiedamToUtrecht(page);

  await expect(page.getByTestId('realtime-note')).toHaveText(
    'Live delays applied: times include delays, cancellations and platform changes known to ' +
      'your server when you searched (live data 20 s old).',
  );
  await expect(page.getByTestId('live-status')).toHaveText('Live: 20 s old');
  const official = page.getByRole('region', { name: 'Official-style options' });
  await expect(official.getByRole('link').first()).toContainText('08:08 → 09:33'); // planned 09:28

  // Refresh: the same question; now the server's live data is too old to use.
  server.search = (request: SearchRequest) => ({
    ...sampleFor(request),
    realtime: { kind: 'planned', reason: 'stale' },
  });
  await page.getByRole('button', { name: 'Refresh' }).click();
  await expect(page.getByTestId('realtime-note')).toHaveText(
    'Planned times only (live data too old): delays, cancellations and platform changes are not included.',
  );
  await expect(page.getByTestId('live-status')).toHaveText(
    'Planned times only (live data too old)',
  );
  await expect(official.getByRole('link').first()).toContainText('08:08 → 09:28');
  const searches = server.requests.filter((r) => r.path === '/api/search');
  expect(searches).toHaveLength(2);
  // The same question, naming the earlier departures the first answer searched (decision M17).
  expect(searches[1]?.body).toEqual({ ...(searches[0]?.body as object), earlierS: 1800 });
  expect(csp).toEqual([]);
});
