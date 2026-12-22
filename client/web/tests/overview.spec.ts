import { test, expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test('overview separates portfolio outcomes from published market data', async ({ page }) => {
  test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Uses an isolated workspace');
  await page.goto('/signup');
  await page.getByLabel('Full name').fill('Amina Bello');
  await page.getByLabel('Organization').fill('North Energy');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  await expect(page).toHaveTitle('Overview · Alken');
  const sidebar = page.getByRole('navigation', { name: 'Workspace' });
  await expect(sidebar.getByRole('link', { name: 'Overview' })).toHaveAttribute(
    'aria-current',
    'page',
  );
  await expect(sidebar.getByRole('button', { name: 'Log out' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Overview' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Add asset' })).toHaveCount(0);
  await expect(page.getByText('Save your recovery code')).toHaveCount(0);
  await expect(page.locator('.workspace-body header')).not.toContainText('North Energy');
  await expect(page.locator('.workspace-profile')).toContainText('Amina Bello');
  await expect(page.getByLabel('Overview market')).toHaveCSS('padding-right', '40px');
  await expect(page.getByLabel('Overview market')).toHaveCSS('padding-left', '42px');
  await expect(page.getByRole('heading', { name: 'Add your first asset' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Register asset' })).toHaveAttribute(
    'href',
    '/dashboard/assets/new',
  );
  await expect(page.getByRole('heading', { name: 'Latest result' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Collapse sidebar' }).click();
  await expect(sidebar.getByRole('link', { name: 'Assets' })).toBeVisible();
  await page.getByRole('button', { name: 'Expand sidebar' }).click();
  await expect(page.getByRole('combobox', { name: 'Overview market' })).toHaveValue('caiso');
  await expect(page.getByRole('link', { name: 'Explore prices' })).toBeVisible();
  await expect(page.locator('.market-glance')).not.toContainText('Loading…');
  const report = await page
    .locator('.market-glance time')
    .getAttribute('datetime', { timeout: 1000 })
    .catch(() => null);
  for (const width of [1440, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByRole('heading', { name: 'Recent schedules' })).toHaveCount(0);
    await expect(page.locator('.workspace-profile')).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    if (process.env.ALKEN_OVERVIEW_SHOTS) {
      await page.screenshot({
        path: process.env.ALKEN_OVERVIEW_SHOTS + '/' + width + '.png',
        fullPage: true,
      });
    }
  }
  await page.getByRole('button', { name: 'Menu' }).click();
  await expect(sidebar.getByRole('button', { name: 'Log out' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Menu', exact: true })).toBeFocused();
  await page.getByRole('link', { name: 'Explore prices' }).click();
  await expect(page.getByLabel('Product')).toHaveValue('day-ahead');
  await expect(page).toHaveTitle('Market prices · Alken');
  if (report) await expect(page.getByLabel('Operating day')).toHaveValue(report);
  expect((await page.request.get('/customer/customers/2026-12-16/day-ahead-1')).status()).toBe(404);
  expect((await page.request.get('/customer/planner/jobs')).status()).toBe(404);
});
