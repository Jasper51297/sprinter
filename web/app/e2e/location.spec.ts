// "Use my location": with the position allowed, the nearest station is chosen on the phone and
// no request carries the position; with it refused, the field says so.
import { expect, test } from '@playwright/test';
import { appReady, fakeServer, SAMPLE_NOW } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

/** Beside Schiedam Centrum (and beside the RET "Onbekend" area the server flags). */
const HERE = { latitude: 51.9215, longitude: 4.40895 };

test('allowed: the nearest station, and the position stays on the phone', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation(HERE);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  await page.goto('/');
  await appReady(page);
  await page.getByLabel('From', { exact: true }).click();
  await page.getByRole('option', { name: 'Use my location' }).click();
  await expect(page.getByLabel('From', { exact: true })).toHaveValue('Schiedam Centrum');
  await expect(page.getByText(/^Nearest station: Schiedam Centrum, \d+ m away\.$/)).toBeVisible();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
  for (const r of server.requests) {
    const sent = `${r.path} ${JSON.stringify(r.body)}`;
    expect(sent).not.toMatch(/51\.92|4\.40|latitude|longitude/);
  }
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
