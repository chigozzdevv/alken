import { expect, test } from '@playwright/test';

test('market selection updates the location and testnet coverage', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Data Centers');
  await expect(page.getByRole('button', { name: /Play video/ })).toBeVisible();
  const hero = page.locator('.hero');
  const nav = page.getByRole('navigation', { name: 'Primary' });
  const header = page.getByRole('banner');
  await expect(header).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(header.locator('.wordmark')).toHaveCSS('fill', 'rgb(255, 255, 255)');
  await expect(hero).not.toContainText(/Finalized block|Matched scenarios|Bittensor testnet|Leaderboard/i);
  await nav.getByRole('link', { name: 'Markets' }).click();
  await expect(header).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await expect(header.locator('.wordmark')).toHaveCSS('fill', 'rgb(15, 15, 15)');
  await page.getByRole('button', { name: /IESO/ }).click();
  await expect(page.getByText('Ontario Zonal Price')).toBeVisible();
  await expect(page.getByText('Day-ahead and real-time')).toBeVisible();
  await page.getByRole('button', { name: /Great Britain/ }).click();
  await expect(page.getByText('30 minutes')).toBeVisible();
  await nav.getByRole('link', { name: 'Network' }).click();
  await expect(page.getByRole('heading', { name: 'Competition status' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Leaderboard' })).toHaveAttribute('href', '#leaderboard');
});

test('the audience types out while the video plays and stays readable when paused', async ({ page }) => {
  await page.goto('/');
  const name = page.locator('.audience span');
  await expect(name).toHaveText('Data Centers');
  await page.getByRole('button', { name: /Play video/ }).click();
  await page.waitForFunction(() => {
    const partial = document.querySelector('.audience span')?.textContent;
    return partial && partial.length < 'Data Centers'.length && 'Data Centers'.startsWith(partial);
  });
  await expect(name).toHaveText('Data Centers');
  await expect(name).toHaveText('Battery Operators', { timeout: 8000 });
  await page.getByRole('button', { name: /Pause video/ }).click();
  await expect(name).toHaveText('Battery Operators');
  await expect(name).toHaveAttribute('data-writing', 'false');
});

test('mobile navigation and protected dashboard', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 });
  await page.goto('/');
  await expect(page.getByRole('link', { name: 'Sign up', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Open menu' }).click();
  await expect(page.getByRole('banner')).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeFocused();
  await expect(page.getByRole('banner')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await page.getByRole('button', { name: 'Open menu' }).click();
  await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Log in' }).click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await page.goto('/dashboard');
  await page.waitForURL('**/login');
});
