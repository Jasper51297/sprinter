// Favourites, stored with the account: one tap searches, leaving now; the chosen pair can be
// added; the favourites screen renames and removes them, sending the whole list.
import type { Favourite, SearchRequest } from '@sprinter/contracts';
import { expect, test } from '@playwright/test';
import { appReady, expectCleanRequests, fakeServer, SAMPLE_NOW } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

const SDM = 'stoparea:17964';
const UT = 'stoparea:17843';

test('a favourite searches in one tap; the chosen pair is added; renamed and removed', async ({
  page,
}) => {
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  server.favourites = [{ fromId: UT, toId: SDM, label: 'Home', available: true }];
  await page.goto('/');
  await appReady(page);
  const row = page.getByRole('region', { name: 'Favourites' });
  await row.getByRole('button', { name: /Home/ }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
  const search = server.requests.find((r) => r.path === '/api/search')?.body as SearchRequest;
  expect(search).toMatchObject({ from: UT, to: SDM, departAfter: SAMPLE_NOW });

  await page.getByRole('link', { name: 'Search' }).click();
  await page.getByLabel('From', { exact: true }).fill('schied');
  await page.getByRole('option', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To', { exact: true }).fill('ut');
  await page.getByRole('option', { name: /Utrecht Centraal/ }).click();
  await page.getByRole('button', { name: 'Add to favourites' }).click();
  await expect(page.getByText('This journey is one of your favourites.')).toBeVisible();
  const puts = () =>
    server.requests
      .filter((r) => r.method === 'PUT' && r.path === '/api/favourites')
      .map((r) => (r.body as { favourites: Favourite[] }).favourites);
  expect(puts()[0]).toEqual([
    { fromId: UT, toId: SDM, label: 'Home' },
    { fromId: SDM, toId: UT, label: null },
  ]);

  await page.getByRole('link', { name: 'Edit favourites' }).click();
  await page.getByLabel('Name (optional)').nth(1).fill('Work');
  await page.getByRole('button', { name: 'Save name' }).nth(1).click();
  await expect(page.getByText('Saved.')).toBeVisible();
  expect(puts()[1]?.[1]).toEqual({ fromId: SDM, toId: UT, label: 'Work' });
  await page.getByRole('button', { name: 'Remove Home' }).click();
  await expect(page.getByRole('button', { name: 'Remove Home' })).toHaveCount(0);
  expect(puts()[2]).toEqual([{ fromId: SDM, toId: UT, label: 'Work' }]);
  expectCleanRequests(server.requests);
});
