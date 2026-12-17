// Coach advice (decision D30): the itinerary asks the (stand-in) server once which coach to ride
// in, shows it per change with the chance from the trains' positions, and the transfer detail
// says where to ride. Without an NS key on the server nothing of it shows.
import type { CoachRequest, CoachView, Itinerary, TransferLeg } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import {
  appReady,
  expectCleanRequests,
  fakeServer,
  SAMPLE,
  SAMPLE_NOW,
  searchSchiedamToUtrecht,
  watchCsp,
  BEST_BET,
} from './helpers.ts';

test.use({ serviceWorkers: 'block' });

const BEST = SAMPLE.result.aggressive[BEST_BET] as Itinerary;
const LEG = BEST.legs[1] as TransferLeg;

function answer(): CoachView {
  const leg: TransferLeg = { ...LEG, risk: { ...LEG.risk, pMake: 0.42, band: 'low' } };
  return {
    itinerary: {
      ...BEST,
      legs: BEST.legs.map((l, i) => (i === 1 ? leg : l)),
      bet: BEST.bet === null ? null : { ...BEST.bet, pMake: 0.42 },
    },
    changes: [
      {
        leg: 1,
        advice: { coach: 3, coaches: 6, unit: 1, units: 2, source: 'ns', doorToPathM: 4.6 },
        unavailable: null,
      },
    ],
    updated: true,
  };
}

test('coach advice on the itinerary and the transfer detail', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  const asked: CoachRequest[] = [];
  await page.route('**/api/coach', async (route) => {
    asked.push(route.request().postDataJSON() as CoachRequest);
    await route.fulfill({ json: answer() });
  });
  await page.goto('/');
  await appReady(page);
  await searchSchiedamToUtrecht(page);
  await page
    .getByRole('region', { name: 'Sprinter bets' })
    .getByRole('article')
    .nth(BEST_BET)
    .click();

  await expect(page.getByText('coach 3/6')).toBeVisible();
  await expect(page.getByTestId('coach-updated')).toHaveText("Updated with the train's position.");
  await expect(page.getByText('42 % chance (low)').first()).toBeVisible();
  expect(asked).toHaveLength(1);
  expect(asked[0]?.itinerary).toEqual(BEST);

  await page.getByRole('link', { name: 'Transfer details' }).first().click();
  const block = page.getByRole('region', { name: 'Where to ride' });
  await expect(
    block.getByText('Ride in coach 3 of 6, counted from the front (front unit)'),
  ).toBeVisible();
  await expect(block.getByText('Position from NS.')).toBeVisible();
  // Nothing about the journey in any URL.
  for (const r of server.requests) {
    expect(r.path).not.toMatch(/stoparea|5019|28531/);
  }
  expectCleanRequests(server.requests);
  expect(csp).toEqual([]);
});

test('without an NS key on the server, the itinerary looks as before', async ({ page }) => {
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
  await expect(page.getByText('79 % chance (medium)').first()).toBeVisible();
  await expect.poll(() => server.requests.filter((r) => r.path === '/api/coach').length).toBe(1);
  await expect(page.getByText(/coach \d\/\d/)).toHaveCount(0);
  await expect(page.getByTestId('coach-updated')).toHaveCount(0);
});
