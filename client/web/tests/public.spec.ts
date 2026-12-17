import { expect, test } from '@playwright/test';
import { geoContains } from 'd3-geo';
import schedules from '../features/landing/schedules.json' with { type: 'json' };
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
  await expect(page.getByRole('heading', { name: 'Built for your energy needs' })).toBeInViewport();
  await expect(page.getByRole('tab', { name: 'Battery Storage', selected: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'How Alken works' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'How schedules compete' })).toBeVisible();
});

test('solutions compare hourly schedules with their published prices', async ({ page }) => {
  await page.goto('/solutions');
  const tab = page.getByRole('tab', { selected: true });
  const panel = page.getByRole('tabpanel');
  const plot = panel.getByRole('slider');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Built for your energy needs');
  await expect(panel.getByRole('link', { name: 'Get started' })).toHaveAttribute('href', '/signup');
  await expect(plot).toHaveAttribute('aria-valuetext', /13:00 PST, Charging 5 MW, \$43.36/);
  await expect(panel.getByRole('link', { name: 'Testnet evaluation' })).toHaveAttribute(
    'href',
    '/network/index.html?scenario=2026-12-16/day-ahead-2/caiso/00',
  );
  await plot.press('Home');
  await expect(plot).toHaveAttribute('aria-valuenow', '0');
  await plot.press('End');
  await expect(plot).toHaveAttribute('aria-valuenow', '23');
  await plot.press('ArrowLeft');
  await expect(plot).toHaveAttribute('aria-valuenow', '22');
  const bounds = (await plot.boundingBox())!;
  await plot.hover({ position: { x: (bounds.width * 6.5) / 24, y: 12 } });
  await expect(plot).toHaveAttribute('aria-valuetext', /06:00 PST, Discharging 5 MW, \$64.32/);

  await tab.press('ArrowRight');
  await expect(tab).toHaveText('Power Generation');
  await expect(tab).toBeFocused();
  await expect(panel).toContainText('Historical solar model');
  await expect(panel.getByRole('link', { name: 'Testnet evaluation' })).toHaveCount(0);
  await expect(plot).toHaveAttribute('aria-valuetext', /17:00 PST, Grid export 11.333 MW, \$57.17/);
  await tab.press('End');
  await expect(tab).toHaveText('Flexible Consumption');
  await expect(plot).toHaveAttribute('aria-valuetext', /07:00 EST, Power use 0 MW, \$91.45/);
  await expect(panel.getByRole('link', { name: 'Testnet evaluation' })).toHaveAttribute(
    'href',
    '/network/index.html?scenario=2026-12-16/day-ahead-2/miso/04',
  );
  await tab.press('ArrowRight');
  await expect(tab).toHaveText('Battery Storage');
});

test('solution links open the matching public evaluation certificates', async ({ page }) => {
  test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires the public subnet 713 snapshot');
  for (const [name, sample] of [
    ['Battery Storage', schedules.storage],
    ['Flexible Consumption', schedules.consumer],
  ] as const) {
    await page.goto('/solutions');
    await page.getByRole('tab', { name }).click();
    await page.getByRole('link', { name: 'Testnet evaluation' }).click();
    const row = page.locator('.case-values').filter({ hasText: sample.certificate });
    await expect(row).toBeInViewport({ timeout: 20000 });
    await expect(row).toContainText('Forecast');
  }
});

test('the mobile solutions tour supports tapping the tabs and chart', async ({
  browser,
  baseURL,
}) => {
  const page = await browser.newPage({
    baseURL,
    hasTouch: true,
    viewport: { width: 320, height: 640 },
    reducedMotion: 'reduce',
  });
  await page.goto('/#solutions');
  await expect(page.getByRole('tab', { name: 'Battery Storage', selected: true })).toBeInViewport();
  for (const name of ['Power Generation', 'Flexible Consumption', 'Battery Storage']) {
    await page.getByRole('tab', { name }).tap();
    const plot = page.getByRole('slider');
    await plot.tap({ position: { x: 2, y: 16 } });
    await expect(plot).toHaveAttribute('aria-valuenow', '0');
    expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320);
  }
  await page.close();
});

test('How Alken works follows one testnet battery from limits through settlement', async ({
  page,
}) => {
  await page.goto('/#how-it-works');
  const workflow = page.getByRole('region', { name: 'How Alken works' });
  const tab = workflow.getByRole('tab', { selected: true });
  const panel = workflow.getByRole('tabpanel');
  await expect(workflow.getByRole('heading', { level: 2 })).toBeInViewport();
  await expect(tab).toHaveAccessibleName('Connect your assets');
  await expect(panel).toContainText('20 of 40 MWh');
  await expect(panel).toContainText('91.8%');
  await expect(panel).toContainText('CAISO · NP15 trading hub');
  await expect(panel.locator('time')).toHaveText('16 Dec 2026');
  await expect(panel.getByRole('link', { name: 'Testnet example' })).toHaveCount(0);
  await tab.press('ArrowDown');
  await expect(tab).toHaveAccessibleName('Get your schedule');
  await expect(tab).toBeFocused();
  const slider = panel.getByRole('slider', { name: 'Battery power interval' });
  await expect(slider).toHaveAttribute('max', '23');
  await slider.press('End');
  await expect(slider).toHaveAttribute('aria-valuetext', '23:00 PST · Idle');
  for (let i = 0; i < 6; i++) await slider.press('ArrowLeft');
  await expect(panel.getByRole('status')).toHaveText('17:00 PST · Discharge 5 MW');
  for (let i = 0; i < 4; i++) await slider.press('ArrowLeft');
  await expect(panel.getByRole('status')).toHaveText('13:00 PST · Charge 5 MW');
  await tab.press('End');
  await expect(tab).toHaveAccessibleName('Measure performance');
  await expect(panel.getByRole('heading')).toHaveText('Modeled profit');
  await expect(panel).toContainText('Forecast miner’s schedule');
  await expect(panel.locator('b')).toHaveText(['USD 149.95', 'USD 149.72', 'USD 219.92']);
  await tab.press('Home');
  await expect(panel.getByRole('heading')).toHaveText('Battery storage');
});

test('the walkthrough loops every eight seconds while in view and respects reduced motion', async ({
  page,
}) => {
  await page.clock.install();
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/');
  const walkthrough = page.locator('#how-it-works');
  const selected = walkthrough.getByRole('tab', { selected: true });
  const panel = walkthrough.getByRole('tabpanel');
  await expect(walkthrough).not.toBeInViewport();
  await page.clock.fastForward(9000);
  await expect(selected).toHaveAccessibleName('Connect your assets');

  await walkthrough.scrollIntoViewIfNeeded();
  await expect(panel).toHaveAttribute('aria-live', 'off');
  await page.clock.fastForward(6000);
  await expect(selected).toHaveAccessibleName('Connect your assets');
  await page.clock.fastForward(2100);
  await expect(selected).toHaveAccessibleName('Get your schedule');
  await page.clock.fastForward(8000);
  await expect(selected).toHaveAccessibleName('Measure performance');
  await page.clock.fastForward(8000);
  await expect(selected).toHaveAccessibleName('Connect your assets');

  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(panel).toHaveAttribute('aria-live', 'polite');
  await expect(walkthrough.locator('.workflow-view')).toHaveCSS('animation-name', 'none');
  await page.clock.fastForward(9000);
  await expect(selected).toHaveAccessibleName('Connect your assets');
});

test('hover and manual chart exploration pause the walkthrough', async ({ page }) => {
  await page.clock.install();
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.goto('/#how-it-works');
  const walkthrough = page.locator('#how-it-works');
  const selected = walkthrough.getByRole('tab', { selected: true });
  const panel = walkthrough.getByRole('tabpanel');
  await expect(panel).toHaveAttribute('aria-live', 'off');
  await selected.hover();
  await expect(panel).toHaveAttribute('aria-live', 'polite');
  await page.clock.fastForward(9000);
  await expect(selected).toHaveAccessibleName('Connect your assets');
  await page.mouse.move(1, 1);
  await expect(panel).toHaveAttribute('aria-live', 'off');
  await page.clock.fastForward(8100);
  await expect(selected).toHaveAccessibleName('Get your schedule');

  const slider = walkthrough.getByRole('slider');
  await slider.press('ArrowRight');
  await page.clock.fastForward(9000);
  await expect(slider).toBeFocused();
  await expect(slider).toHaveValue('1');
  await walkthrough.getByRole('tab', { name: 'Measure performance' }).click();
  await page.mouse.move(1, 1);
  await page.clock.fastForward(9000);
  await expect(selected).toHaveAccessibleName('Measure performance');
  await selected.blur();
  await expect(panel).toHaveAttribute('aria-live', 'off');
});

test('the walkthrough matches the public battery evaluation', async ({ request }) => {
  test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires the public subnet 713 snapshot');
  const response = await request.get('/network/status.json');
  expect(response.ok()).toBeTruthy();
  const { scenario, certificate, asset, uid, outcome } = schedules.storage;
  const { netuid, evaluations } = await response.json();
  expect(netuid).toBe(713);
  const sample = evaluations.find((entry: { id: string }) => entry.id === scenario);
  expect(sample).toMatchObject({
    asset,
    currency: outcome.currency,
    result: {
      certificate,
      baseline: outcome.baseline_profit,
      hindsight: outcome.hindsight_profit,
      profits: { [uid]: outcome.profit },
    },
  });
});

test('the walkthrough supports touch and fits a narrow screen', async ({ browser, baseURL }) => {
  const page = await browser.newPage({
    baseURL,
    hasTouch: true,
    viewport: { width: 320, height: 710 },
    reducedMotion: 'reduce',
  });
  await page.goto('/#how-it-works');
  const section = page.locator('#how-it-works');
  const heading = section.getByRole('heading', { level: 2 });
  await expect(heading).toBeInViewport({ ratio: 1 });
  const header = (await page.getByRole('banner').boundingBox())!;
  expect((await heading.boundingBox())!.y).toBeGreaterThanOrEqual(header.y + header.height);
  for (const [name, heading] of [
    ['Get your schedule', 'Day-ahead schedule'],
    ['Measure performance', 'Modeled profit'],
    ['Connect your assets', 'Battery storage'],
  ]) {
    await section.getByRole('tab', { name }).tap();
    await expect(section.getByRole('tabpanel').getByRole('heading')).toHaveText(heading);
    expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320);
  }
  await page.close();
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
