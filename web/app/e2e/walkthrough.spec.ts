// The first-run walkthrough in a real browser: an account that has not seen it gets it after
// start, steps through it (the open dialog passes the axe scan), and "Done" stores that it was
// seen, so it is gone after a reload.
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { appReady, expectCleanRequests, fakeServer, SAMPLE_NOW, watchCsp } from './helpers.ts';

test.use({ serviceWorkers: 'block' });

test('the walkthrough shows once, and Done stores it with the account', async ({ page }) => {
  const csp = watchCsp(page);
  await page.clock.setFixedTime(SAMPLE_NOW * 1000);
  const server = await fakeServer(page);
  server.settings = { onboarded: false };
  await page.goto('/');
  await appReady(page);
  const dialog = page.getByRole('dialog', { name: 'Welcome to Sprinter' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText('Step 1 of 3')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Next' })).toBeFocused();
  await dialog.getByRole('button', { name: 'Next' }).click();
  await expect(dialog.getByRole('heading', { name: 'Live mode at the change' })).toBeVisible();
  await dialog.getByRole('button', { name: 'Next' }).click();
  await expect(dialog.getByRole('heading', { name: 'How fast are you?' })).toBeVisible();
  // The open dialog passes the accessibility scan (serious and critical rules).
  const scan = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  expect(
    scan.violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => v.id),
  ).toEqual([]);
  await dialog.getByRole('button', { name: 'Done' }).click();
  await expect(dialog).toHaveCount(0);

  const put = server.requests.filter(
    (r) => r.method === 'PUT' && r.path === '/api/account/settings',
  );
  expect(put).toHaveLength(1);
  expect(put[0]?.body).toEqual({ onboarded: true });
  expect(server.settings).toEqual({ onboarded: true, excludedModes: [] });

  await page.reload();
  await appReady(page);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expectCleanRequests(server.requests);
  expect(csp).toEqual([]);
});
