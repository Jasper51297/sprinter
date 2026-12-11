import { expect, type Page } from '@playwright/test';

/** Collects Content-Security-Policy violations reported by the browser. */
export function watchCsp(page: Page): string[] {
  const violations: string[] = [];
  page.on('console', (msg) => {
    if (/Content Security Policy/i.test(msg.text())) {
      violations.push(msg.text());
    }
  });
  return violations;
}

/** Schiedam Centrum → Amsterdam Centraal, leave now, default profile. */
export async function searchSchiedamToAmsterdam(page: Page): Promise<void> {
  await page.getByLabel('From').fill('schied');
  await page.getByRole('button', { name: /Schiedam Centrum/ }).click();
  await page.getByLabel('To').fill('asd');
  await page.getByRole('button', { name: /Amsterdam Centraal/ }).click();
  await page.getByRole('button', { name: 'Search' }).click();
  await expect(page.getByRole('heading', { name: 'Sprinter bets' })).toBeVisible();
}
