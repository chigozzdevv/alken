import { expect, test } from '@playwright/test';
import { geoContains } from 'd3-geo';
import { regions } from '../lib/catalog';

test('market markers sit on land inside their named regions', async ({ request }) => {
  const response = await request.get('/coverage/earth.json');
  expect(response.ok()).toBeTruthy();
  const atlas = await response.json();
  for (const region of regions) {
    const point: [number, number] = [region.longitude, region.latitude];
    expect(geoContains(atlas.regions[region.id], point), region.name).toBe(true);
    expect(geoContains(atlas.land, point), region.name).toBe(true);
    expect(geoContains(atlas.lakes, point), region.name).toBe(false);
  }
});

test('market selection updates the location and testnet coverage', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Data Centers');
  await expect(page.getByRole('button', { name: /Play video/ })).toBeVisible();
  const hero = page.locator('.hero');
  const nav = page.getByRole('navigation', { name: 'Primary' });
  const header = page.getByRole('banner');
  await expect(header).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(header.locator('.wordmark')).toHaveCSS('fill', 'rgb(255, 255, 255)');
  await expect(hero).not.toContainText(
    /Finalized block|Matched scenarios|Bittensor testnet|Leaderboard/i,
  );
  await nav.getByRole('link', { name: 'Markets' }).click();
  await expect(header).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await expect(header.locator('.wordmark')).toHaveCSS('fill', 'rgb(15, 15, 15)');
  const markets = page.getByRole('combobox', { name: 'Choose a market' });
  await markets.selectOption({ label: 'IESO · Ontario' });
  await expect(page.getByText('Ontario Zonal Price')).toBeVisible();
  await expect(page.getByText('Day-ahead and real-time')).toBeVisible();
  await markets.selectOption({ label: 'GB · Great Britain' });
  await expect(page.getByText('30 minutes')).toBeVisible();
  await nav.getByRole('link', { name: 'Network' }).click();
  await expect(page.getByRole('heading', { name: 'Competition status' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Leaderboard' })).toHaveAttribute(
    'href',
    '#leaderboard',
  );
});

test('scrolling the globe builds the market list and releases the page after Australia', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/#markets');
  const panel = page.locator('.coverage-panel');
  const visited = panel.locator('.market-stack button');
  const label = panel.locator('.map-label');
  await expect(label).toBeInViewport();
  await expect(visited).toHaveCount(1);
  await expect(label).toContainText('California');
  await page.mouse.wheel(0, 410);
  await expect(visited).toHaveCount(2);
  await expect(label).toContainText('Illinois');
  await page.mouse.wheel(0, -410);
  await expect(visited).toHaveCount(1);
  await panel
    .getByRole('combobox', { name: 'Choose a market' })
    .selectOption({ label: 'WEM · Western Australia' });
  await expect(panel.locator('.market-position span')).toHaveText('6 / 6');
  await expect(panel.getByText('South West grid (SWIS)')).toBeVisible();
  await expect(visited).toHaveCount(6);
  await expect(label).toContainText('Western Australia');
  await expect(panel.getByRole('button', { name: 'Next market' })).toBeDisabled();
  await page.mouse.wheel(0, 800);
  await expect(page.getByRole('heading', { name: 'How schedules compete' })).toBeInViewport();
});

test('the small-screen globe keeps the label, list and navigation in view', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/#markets');
  const next = page.getByRole('button', { name: 'Next market' });
  const label = page.locator('.map-label');
  await expect(label).toBeInViewport();
  const start = await next.boundingBox();
  for (const name of [
    'Illinois',
    'Ontario',
    'Great Britain',
    'New South Wales',
    'Western Australia',
  ]) {
    await next.click();
    await expect(label).toContainText(name);
    await expect(label).toBeInViewport({ ratio: 1 });
    await expect(page.locator('.market-detail a')).toBeInViewport({ ratio: 1 });
    expect(await next.boundingBox()).toEqual(start);
  }
  await expect(page.locator('.market-stack button')).toHaveCount(6);
  await page
    .locator('.market-stack')
    .getByRole('button', { name: /Ontario/ })
    .click();
  await expect(label).toContainText('Ontario');
  await expect(page.locator('.market-stack button')).toHaveCount(3);
  expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320);
});

test('the audience types out while the video plays and stays readable when paused', async ({
  page,
}) => {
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
  await page
    .getByRole('navigation', { name: 'Primary' })
    .getByRole('link', { name: 'Log in' })
    .click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await page.goto('/dashboard');
  await page.waitForURL('**/login');
});
