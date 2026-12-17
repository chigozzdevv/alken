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

test('place names support keyboard navigation and market details', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Data Centers');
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
  const current = page.locator('.market-stack [aria-current]');
  await current.focus();
  await page.keyboard.press('ArrowDown');
  await expect(current).toHaveText('Illinois');
  await expect(current).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(current).toHaveText('Ontario');
  const pin = page.locator('.map-label summary');
  await expect(pin).toHaveText('IESO');
  await expect(page.locator('.map-details')).toBeHidden();
  await pin.press('Enter');
  await expect(page.getByText('Ontario Zonal Price')).toBeVisible();
  await expect(page.getByText('Day-ahead and real-time')).toBeVisible();
  await current.press('ArrowDown');
  await expect(pin).toHaveText('GB');
  await expect(page.locator('.map-details')).toBeHidden();
  await pin.click();
  await expect(page.getByText('30-minute intervals')).toBeVisible();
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
  const label = panel.locator('.map-label summary');
  await expect(label).toBeInViewport();
  await expect(visited).toHaveCount(1);
  await expect(label).toHaveText('CAISO');
  await expect(visited).toHaveText(['California']);
  await page.mouse.wheel(0, 410);
  await expect(visited).toHaveCount(2);
  await expect(label).toHaveText('MISO');
  await expect(visited).toHaveText(['California', 'Illinois']);
  await page.mouse.wheel(0, -410);
  await expect(visited).toHaveCount(1);
  await expect(panel.getByRole('combobox')).toHaveCount(0);
  await expect(panel.getByRole('button', { name: /^(Next|Previous) market$/ })).toHaveCount(0);
  await expect(panel).not.toContainText(/\d+\s*\/\s*6/);
  await visited.first().press('End');
  await expect(visited).toHaveText(regions.map((r) => r.name));
  await expect(panel.locator('img')).toHaveCount(1);
  await expect(panel).not.toContainText(/matched scenarios/i);
  await expect(label).toHaveText('WEM');
  await expect(panel.getByText('South West grid (SWIS)')).toBeHidden();
  await label.click();
  await expect(panel.getByText('South West grid (SWIS)')).toBeVisible();
  await page.mouse.wheel(0, 800);
  await expect(page.getByRole('heading', { name: 'How schedules compete' })).toBeInViewport();
});

test('the small-screen globe keeps the label, list and navigation in view', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/#markets');
  const heading = page.getByRole('heading', { name: 'Market coverage' });
  const label = page.locator('.map-label summary');
  const current = page.locator('.market-stack [aria-current]');
  await expect(label).toBeInViewport();
  const start = await heading.boundingBox();
  for (const name of [
    'Illinois',
    'Ontario',
    'Great Britain',
    'New South Wales',
    'Western Australia',
  ]) {
    await page.mouse.wheel(0, 305);
    await expect(current).toHaveText(name);
    await expect(label).toBeInViewport({ ratio: 1 });
    await expect(current).toBeInViewport({ ratio: 1 });
    await label.click();
    await expect(page.locator('.map-details')).toBeInViewport({ ratio: 1 });
    expect(await heading.boundingBox()).toEqual(start);
  }
  await expect(page.locator('.market-stack button')).toHaveCount(6);
  await page
    .locator('.market-stack')
    .getByRole('button', { name: /Ontario/ })
    .click();
  await expect(current).toHaveText('Ontario');
  await expect(page.locator('.market-stack button')).toHaveCount(3);
  await current.press('ArrowUp');
  await expect(current).toHaveText('Illinois');
  await current.press('Home');
  await expect(current).toHaveText('California');
  await expect(current).toBeFocused();
  expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320);
});

test('the hero autoplays without controls and respects reduced motion', async ({ page }) => {
  await page.goto('/');
  const video = page.locator('.hero video');
  const name = page.locator('.audience span');
  const toggle = page.getByRole('button', { name: /play video|pause video/i });
  await expect(toggle).toHaveCount(0);
  await expect(video).toHaveJSProperty('controls', false);
  await expect(video).toHaveJSProperty('paused', true);
  await expect(name).toHaveText('Data Centers');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await expect(video).toHaveJSProperty('paused', false);
  await expect(toggle).toHaveCount(0);
  await page.waitForFunction(() => {
    const partial = document.querySelector('.audience span')?.textContent;
    return partial && partial.length < 'Data Centers'.length && 'Data Centers'.startsWith(partial);
  });
  await expect(name).toHaveText('Data Centers');
  await expect(name).toHaveText('Battery Operators', { timeout: 8000 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(video).toHaveJSProperty('paused', true);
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
