// Later options (decision M20) and the modes of transport (decision D34) in the browser: "Later
// options" asks the hour after the departures shown and adds its options to the lists; turning
// a mode off in Settings stores it with the account, and the next search leaves it out.
import type { Itinerary, SearchRequest, SearchView } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  fakeServer,
  SAMPLE,
  SAMPLE_NOW,
  sampleFor,
  searchSchiedamToUtrecht,
  watchCsp,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

const HOUR = 3600;

/** `it` an hour later, on other trips. */
function later(it: Itinerary): Itinerary {
  return {
    ...it,
    departure: it.departure + HOUR,
    arrival: it.arrival + HOUR,
    legs: it.legs.map((leg) =>
      leg.kind === 'ride'
        ? {
            ...leg,
            tripId: `${leg.tripId}+1h`,
            departure: leg.departure + HOUR,
            arrival: leg.arrival + HOUR,
          }
        : leg,
    ),
  };
}

test('Later options adds the next hour to both lists', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  server.search = (request: SearchRequest): SearchView => {
    const view = sampleFor(request);
    if (request.earlierS !== 0) {
      return view; // the question itself
    }
    const w = SAMPLE.result.window;
    return {
      ...view,
      result: {
        ...view.result,
        window: w === null ? null : { start: w.start + HOUR, end: w.end + HOUR },
        baseline: SAMPLE.result.baseline.map(later),
        aggressive: SAMPLE.result.aggressive.map(later),
      },
    };
  };
  await page.goto('/');
  await appReady(page);
  await searchSchiedamToUtrecht(page);
  const bets = page.getByRole('region', { name: 'Sprinter bets' }).getByRole('article');
  await expect(bets).toHaveCount(SAMPLE.result.aggressive.length);

  await page.getByRole('button', { name: 'Later options' }).click();
  const added = SAMPLE.result.aggressive.length + SAMPLE.result.baseline.length;
  await expect(page.getByText(`${added} more options.`)).toBeVisible();
  await expect(bets).toHaveCount(2 * SAMPLE.result.aggressive.length);
  const searches = server.requests.filter((r) => r.path === '/api/search');
  expect(searches).toHaveLength(2);
  expect(searches[1]?.body).toMatchObject({
    departAfter: SAMPLE.result.window?.end,
    earlierS: 0,
    windowS: HOUR,
  });
  expect(csp).toEqual([]);
});

test('a mode turned off in Settings is left out of the next search', async ({ page }) => {
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await page.getByRole('link', { name: 'Settings' }).click();
  const modes = page.getByRole('group', { name: 'Modes of transport' });
  await expect(modes.getByRole('checkbox')).toHaveCount(4);
  await modes.getByRole('checkbox', { name: 'Bus' }).uncheck();
  await expect(modes.getByRole('checkbox', { name: 'Bus' })).not.toBeChecked();
  const put = server.requests.filter(
    (r) => r.method === 'PUT' && r.path === '/api/account/settings',
  );
  expect(put.map((r) => r.body)).toEqual([{ excludedModes: ['bus'] }]);
  expect(server.settings.excludedModes).toEqual(['bus']);

  await page.getByRole('link', { name: 'Search' }).click();
  await searchSchiedamToUtrecht(page);
  const search = server.requests.find((r) => r.path === '/api/search');
  expect((search?.body as SearchRequest).modes).toEqual(['metro', 'rail', 'tram']);
});
