// What the server learned from your outcomes: History's "where you beat the model" and the
// learning switch in Settings, against a stand-in server with a mocked /api/calibration.
import type { CalibrationView } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import { enterToken, fakeServer, NOTHING_LEARNED, SAMPLE_NOW, watchCsp } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

const LEARNED: CalibrationView = {
  ...NOTHING_LEARNED,
  inUse: true,
  outcomes: 6,
  outcomesUsed: 6,
  effectiveOutcomes: 6,
  overall: { profileId: null, factor: 0.97, outcomes: 6, effectiveOutcomes: 6 },
  profiles: [{ profileId: 'running', factor: 0.94, outcomes: 6, effectiveOutcomes: 6 }],
  stations: [
    {
      complexId: 'stoparea:17894',
      name: 'Rotterdam Centraal',
      outcomes: 6,
      room: 4,
      just: 1,
      missed: 1,
      timed: 4,
      medianVsModelS: -11,
      pairs: [
        {
          fromPlatform: { id: '2993768', code: '6', mode: 'rail' },
          toPlatform: { id: '2993758', code: '14', mode: 'rail' },
          outcomes: 6,
          room: 4,
          just: 1,
          missed: 1,
          timed: 4,
          medianVsModelS: -11,
          lastAt: SAMPLE_NOW - 3600,
          corrections: [
            { bucket: 'weekday-peak', correctionS: -4.6, outcomes: 6, effectiveOutcomes: 6 },
          ],
        },
      ],
    },
  ],
};

test('History shows where you beat the model; Settings switches learning off', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  server.calibration = LEARNED;
  await page.goto('/');
  await enterToken(page);

  await page.getByRole('link', { name: 'History' }).click();
  const summary = page.getByRole('region', { name: 'Where you beat the model' });
  await expect(summary.getByRole('heading', { name: 'Rotterdam Centraal' })).toBeVisible();
  await expect(
    summary.getByText('11 s faster than the model (median of 4 with seconds noted)').first(),
  ).toBeVisible();
  await expect(summary.getByText('platform 6 → platform 14')).toBeVisible();
  await expect(
    summary.getByText('Learned correction: −5 s on weekday peak (from 6 outcomes)'),
  ).toBeVisible();
  await expect(
    summary.getByText(/Searches use what your server learned from 6 outcomes/),
  ).toBeVisible();

  await page.getByRole('link', { name: 'Settings' }).click();
  const learning = page.getByRole('region', { name: 'Learning from your outcomes' });
  await expect(
    learning.getByText('Running: ×0.94 (6 % faster than the model), from 6 outcomes'),
  ).toBeVisible();
  await learning
    .getByRole('checkbox', { name: 'Plan with what was learned from my outcomes' })
    .uncheck();
  await expect(
    learning.getByText('Learning off: searches will use the model as it is.'),
  ).toBeVisible();
  const put = server.requests.find(
    (r) => r.method === 'PUT' && r.path === '/api/calibration/settings',
  );
  expect(put?.body).toEqual({ enabled: false, learnFrom: null });
  expect(csp).toEqual([]);
});
