import { expect, test } from '@playwright/test';
import { searchSchiedamToAmsterdam, watchCsp } from './helpers.ts';

test('the app installs its service worker and searches offline after the first load', async ({
  page,
  context,
}) => {
  const csp = watchCsp(page);
  await page.goto('/');
  await expect(page.getByText('Demo data')).toBeVisible();
  // Wait until the service worker is active (the app shell is precached by then).
  await page.evaluate(async () => {
    await navigator.serviceWorker.ready;
  });

  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Plan a journey' })).toBeVisible();
  await searchSchiedamToAmsterdam(page);

  const bets = page.getByRole('region', { name: 'Sprinter bets' });
  await expect(bets.getByRole('article')).toHaveCount(4);
  await expect(bets.getByText('Sprinter estimate — not NS information').first()).toBeVisible();
  await expect(
    page.getByRole('region', { name: 'Official-style options' }).getByRole('link'),
  ).toHaveCount(4);
  expect(csp).toEqual([]);
});

test('the web app manifest is installable', async ({ request }) => {
  const res = await request.get('/manifest.webmanifest');
  expect(res.ok()).toBe(true);
  const manifest = (await res.json()) as { display: string; icons: { sizes: string }[] };
  expect(manifest.display).toBe('standalone');
  expect(manifest.icons.map((i) => i.sizes)).toEqual(
    expect.arrayContaining(['192x192', '512x512']),
  );
});
