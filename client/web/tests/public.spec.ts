import { expect, test } from '@playwright/test';

test('market selection updates the location and testnet coverage', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Data Centers');
  await expect(page.getByRole('button', { name: /Play video/ })).toBeVisible();
  await page.getByRole('button', { name: /IESO/ }).click();
  await expect(page.getByText('Ontario Zonal Price')).toBeVisible();
  await expect(page.getByText('Day-ahead and real-time')).toBeVisible();
  await page.getByRole('button', { name: /Great Britain/ }).click();
  await expect(page.getByText('30 minutes')).toBeVisible();
  await page.getByRole('link', { name: 'Leaderboard' }).click();
  await expect(page.getByRole('heading', { name: 'Competition status' })).toBeVisible();
});

test('mobile navigation and protected dashboard', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto('/');
  await page.getByRole('button', { name: 'Open menu' }).click();
  await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Log in' }).click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await page.goto('/dashboard');
  await page.waitForURL('**/login');
});
