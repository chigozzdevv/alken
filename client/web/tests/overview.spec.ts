import { test, expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test('overview separates portfolio outcomes from published market data', async ({ page }) => {
  test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Uses an isolated workspace');
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('North Energy');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('button', { name: 'Dismiss recovery code' }).click();
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Add asset' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Overview market' })).toHaveValue('caiso');
  await expect(page.getByRole('link', { name: 'Explore prices' })).toBeVisible();
  await expect(page.locator('.market-glance')).not.toContainText('Loading…');
  const report = await page.locator('.market-glance time').getAttribute('datetime', { timeout: 1000 }).catch(() => null);
  for (const width of [1440, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByRole('heading', { name: 'Recent schedules' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if (process.env.ALKEN_OVERVIEW_SHOTS) {
      await page.screenshot({ path: process.env.ALKEN_OVERVIEW_SHOTS + '/' + width + '.png', fullPage: true });
    }
  }
  await page.getByRole('link', { name: 'Explore prices' }).click();
  await expect(page.getByLabel('Product')).toHaveValue('day-ahead');
  if (report) await expect(page.getByLabel('Operating day')).toHaveValue(report);
  expect((await page.request.get('/customer/customers/2026-12-16/day-ahead-1')).status()).toBe(404);
  expect((await page.request.get('/customer/planner/jobs')).status()).toBe(404);
});
