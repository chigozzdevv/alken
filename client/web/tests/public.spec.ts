import { expect, test } from '@playwright/test';
import { geoContains } from 'd3-geo';
import schedules from '../features/landing/schedules.json' with { type: 'json' };
import { regions } from '../lib/catalog';
import { readPerformance } from '../features/landing/performance';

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

test('the first market and flag are visible before JavaScript starts', async ({
  browser,
  baseURL,
}) => {
  const page = await browser.newPage({ baseURL, javaScriptEnabled: false });
  try {
    await page.goto('/#markets');
    await expect(page.locator('.globe-preview svg')).toBeInViewport();
    const label = page.locator('.map-label summary');
    await expect(label).toHaveText('CAISO');
    await expect(label.locator('img')).toHaveAttribute('src', /^data:image\/svg\+xml;base64,/);
    await label.click();
    await expect(page.locator('.map-details')).toContainText('NP15 trading hub');
    await expect(page.locator('.map-details')).toBeVisible();
  } finally {
    await page.close();
  }
});

test('the globe stays visible while its interactive geography loads', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  let release!: () => void;
  const pending = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/coverage/earth.json', async (route) => {
    await pending;
    await route.continue();
  });
  const preview = page.locator('.globe-preview');
  const label = page.locator('.map-label summary');
  try {
    await page.goto('/#markets', { waitUntil: 'domcontentloaded' });
    await expect(preview).toBeInViewport();
    await expect(label).toHaveText('CAISO');
    await page.mouse.wheel(0, 410);
    await expect(page.locator('.market-stack [aria-current]')).toHaveText('Illinois');
    await expect(preview).toBeVisible();
    await expect(preview.locator('.preview-region')).toBeHidden();
    await expect(label).toHaveCount(0);
  } finally {
    release();
  }
  await expect(page.locator('.market-globe canvas')).toHaveAttribute('data-painted', 'true');
  await expect(preview).toBeHidden();
  await expect(label).toHaveText('MISO');
});

test('a failed map request leaves the first market usable without misplacing later pins', async ({
  page,
}) => {
  await page.route('**/coverage/earth.json', (route) => route.abort());
  await page.goto('/#markets');
  const label = page.locator('.map-label summary');
  await expect(page.locator('.globe-preview .preview-region')).toBeVisible();
  await label.click();
  await expect(page.locator('.map-details')).toBeVisible();
  const current = page.locator('.market-stack [aria-current]');
  await current.press('End');
  await expect(page.getByText('Map unavailable')).toBeVisible();
  await expect(label).toHaveCount(0);
  await current.press('Home');
  await expect(label).toHaveText('CAISO');
  await expect(page.locator('.globe-preview')).toBeVisible();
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
  await expect(header).toHaveCSS('background-color', 'rgb(9, 9, 9)');
  await expect(header.locator('.wordmark')).toHaveCSS('fill', 'rgb(245, 245, 245)');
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
  await expect(page.getByRole('heading', { name: 'Network', level: 1, exact: true })).toBeVisible();
  await expect(
    page
      .getByRole('navigation', { name: 'Network views' })
      .getByRole('link', { name: 'Leaderboard' }),
  ).toHaveAttribute('href', '/network#leaderboard');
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
  await expect(page.getByRole('heading', { name: 'Network performance' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'How schedules compete' })).toHaveCount(0);
});

test('the homepage alternates light sections with the dark walkthrough', async ({ page }) => {
  await page.goto('/');
  for (const id of ['solutions', 'workflow-example', 'performance']) {
    await expect(page.locator('#' + id)).toHaveCSS('background-color', 'rgb(250, 250, 250)');
    await expect(page.locator('#' + id)).toHaveCSS('color', 'rgb(15, 15, 15)');
  }
  await expect(page.locator('#how-it-works')).toHaveCSS('background-color', 'rgb(5, 5, 5)');
  await expect(page.locator('#faq')).toHaveCSS('background-color', 'rgb(242, 242, 242)');
});

test('Solutions jumps to the home section and keeps the selected solution', async ({ page }) => {
  await page.goto('/');
  const primary = page.getByRole('navigation', { name: 'Primary' });
  const solutions = primary.getByRole('link', { name: 'Solutions' });
  await expect(solutions).toHaveAttribute('href', '/#solutions');
  await solutions.click();
  await expect(page.locator('#solutions-heading')).toBeInViewport();
  await page.getByRole('tab', { name: 'Power Generation' }).click();
  await page.getByRole('contentinfo').getByRole('link', { name: 'Solutions' }).click();
  await expect(page.getByRole('tab', { name: 'Power Generation', selected: true })).toBeVisible();
  await expect(page.locator('#solutions-heading')).toBeInViewport();
  await primary.getByRole('link', { name: 'Network' }).click();
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(9, 9, 9)');
  await page.setViewportSize({ width: 390, height: 770 });
  await page.getByRole('button', { name: 'Open menu' }).click();
  await solutions.click();
  await expect(page).toHaveURL(/\/#solutions$/);
  await expect(page.locator('#solutions-heading')).toBeInViewport();
});

test('Solutions only accepts tab changes when the matching schedule can render', async ({ page }) => {
  let release!: () => void;
  const pending = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/_next/static/**/*.js', async (route) => {
    await pending;
    await route.continue();
  });
  const section = page.locator('#solutions');
  const load = section.getByRole('tab', { name: 'Flexible Consumption' });
  try {
    await page.goto('/#solutions', { waitUntil: 'commit' });
    await expect(load).toBeDisabled();
  } finally {
    release();
  }
  await load.click();
  await expect(load).toHaveAttribute('aria-selected', 'true');
  await expect(section.getByRole('link', { name: 'Testnet evaluation' })).toHaveAttribute(
    'href',
    '/network?scenario=' + schedules.consumer.scenario,
  );
});

test('solutions compare hourly schedules with their published prices', async ({ page }) => {
  await page.goto('/solutions');
  await expect(page).toHaveURL(/\/#solutions$/);
  const section = page.locator('#solutions');
  const tab = section.getByRole('tab', { selected: true });
  const panel = section.getByRole('tabpanel');
  const plot = panel.getByRole('slider');
  await expect(section.getByRole('heading', { level: 2 })).toHaveText(
    'Built for your energy needs',
  );
  await expect(panel.getByRole('link', { name: 'Get started' })).toHaveAttribute('href', '/signup');
  await expect(plot).toHaveAttribute('aria-valuetext', /13:00 PST, Charging 5 MW, \$43.36/);
  await expect(panel.getByRole('link', { name: 'Testnet evaluation' })).toHaveAttribute(
    'href',
    '/network?scenario=2026-12-16/day-ahead-2/caiso/00',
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
    '/network?scenario=2026-12-16/day-ahead-2/miso/04',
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
    const plot = page.locator('#solutions').getByRole('slider');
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

test('the walkthrough loops every five seconds while in view and respects reduced motion', async ({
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
  await page.clock.fastForward(4000);
  await expect(selected).toHaveAccessibleName('Connect your assets');
  await page.clock.fastForward(1100);
  await expect(selected).toHaveAccessibleName('Get your schedule');
  await page.clock.fastForward(5000);
  await expect(selected).toHaveAccessibleName('Measure performance');
  await page.clock.fastForward(5000);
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
  await page.clock.fastForward(5100);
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

test('network performance counts certified forecasts and filters the same results', async ({
  page,
}) => {
  test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires the public subnet 713 snapshot');
  const response = page.waitForResponse((r) => r.url().endsWith('/network/status.json'));
  await page.goto('/#performance');
  const data = await (await response).json();
  const { results } = readPerformance(data);
  expect(results.length).toBe(data.scores.matched);
  const section = page.getByRole('region', { name: 'Network performance' });
  const chart = section.getByRole('slider');
  const market = section.getByRole('combobox', { name: 'Market' });
  const asset = section.getByRole('combobox', { name: 'Asset type' });
  await expect(section.getByRole('link', { name: 'Explore the network' })).toHaveAttribute(
    'href',
    '/network',
  );

  async function check(rows: typeof results) {
    const forecasts = rows.filter((r) => r.forecast !== null);
    const wins = forecasts.filter((r) => r.forecast! > r.baseline).length;
    const ties = forecasts.filter((r) => r.forecast === r.baseline).length;
    const rate = (wins / forecasts.length).toLocaleString('en-GB', {
      style: 'percent',
      maximumFractionDigits: 1,
    });
    await expect(section).toContainText(`Both validators scored ${rows.length} testnet`);
    await expect(section.locator('strong')).toHaveText(rate);
    await expect(section.locator('.performance-key b')).toHaveText([
      String(wins),
      String(ties),
      String(forecasts.length - wins - ties),
    ]);
    await expect(chart).toHaveAttribute('aria-valuemax', String(forecasts.length));
    await expect(chart.locator('[data-outcome]')).toHaveCount(forecasts.length);
  }

  await check(results);
  await market.selectOption('caiso');
  const california = results.filter((r) => r.market === 'caiso');
  await check(california);
  await asset.selectOption('storage');
  await check(california.filter((r) => r.template === 'storage'));
  await chart.press('Home');
  await expect(chart).toHaveAttribute('aria-valuenow', '1');
  await expect(chart).toHaveAttribute(
    'aria-valuetext',
    /16 Dec · Day-ahead, CAISO · 5 MW battery, forecast USD\s149.95, baseline USD\s149.72, above/,
  );
  await chart.press('ArrowRight');
  await expect(chart).toHaveAttribute('aria-valuenow', '2');
  await chart.press('End');
  await expect(chart).toHaveAttribute(
    'aria-valuenow',
    (await chart.getAttribute('aria-valuemax'))!,
  );
  await market.selectOption('ieso');
  await expect(chart).toHaveAttribute('aria-valuetext', /IESO .*CAD/);
  await check(results.filter((r) => r.market === 'ieso' && r.template === 'storage'));
  const pending = regions.find(
    (region) => !results.some((r) => r.market === region.id && r.template === 'producer'),
  );
  if (pending) {
    await market.selectOption(pending.id);
    await asset.selectOption('producer');
    await expect(section).toContainText('No verified results yet');
    await expect(chart).toHaveCount(0);
    await expect(section.locator('strong')).toHaveCount(0);
  }
});

test('network performance keeps its dated snapshot when a refresh fails on mobile', async ({
  browser,
  baseURL,
}) => {
  test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires a build with testnet data');
  const page = await browser.newPage({
    baseURL,
    hasTouch: true,
    reducedMotion: 'reduce',
    viewport: { width: 320, height: 710 },
  });
  await page.route('**/network/status.json', (route) => route.abort());
  await page.goto('/#performance');
  const section = page.locator('#performance');
  await expect(section).toContainText('Last update');
  const chart = section.getByRole('slider');
  await section.getByLabel('Market', { exact: true }).selectOption('caiso');
  await section.getByLabel('Asset type').selectOption('storage');
  await chart
    .locator('.performance-marks')
    .first()
    .tap({ position: { x: 1, y: 10 } });
  await expect(chart).toHaveAttribute('aria-valuenow', '1');
  await expect(section.locator('.performance-detail')).toContainText('USD 149.95');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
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
  await expect(page.getByRole('banner')).toHaveCSS('background-color', 'rgb(9, 9, 9)');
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

test('FAQ supports keyboard navigation and links back to the measured results', async ({
  page,
}) => {
  await page.goto('/#faq');
  const faq = page.getByRole('region', { name: 'Frequently asked questions' });
  const questions = faq.locator('summary');
  await expect(questions).toHaveCount(7);
  await expect(faq.locator('details[open] summary')).toHaveText('What is Alken?');
  const accuracy = questions.filter({ hasText: 'How accurate' });
  await accuracy.press('Enter');
  await expect(faq.locator('details[open] summary')).toHaveText(
    'How accurate are Alken’s forecasts?',
  );
  await expect(accuracy).toBeFocused();
  await accuracy.press('Space');
  await expect(faq.locator('details[open]')).toHaveCount(0);
  await accuracy.press('Enter');
  await faq.getByRole('link', { name: 'Network performance' }).click();
  await expect(page.getByRole('heading', { name: 'Network performance' })).toBeInViewport();
});

test('the closing action opens signup and the footer connects the public pages', async ({
  page,
}) => {
  await page.goto('/#faq');
  const footer = page.getByRole('contentinfo');
  await expect(
    footer.getByRole('heading', { name: 'Plan your next operating day.' }),
  ).toBeVisible();
  await expect(footer.getByRole('link', { name: 'Leaderboard' })).toHaveAttribute(
    'href',
    '/network#leaderboard',
  );
  await footer.getByRole('link', { name: 'Back to top' }).click();
  await expect(page.getByRole('heading', { level: 1 })).toBeInViewport();
  for (const path of ['/about', '/solutions']) {
    await page.goto(path);
    await footer.getByRole('link', { name: 'FAQs' }).click();
    await expect(
      page.getByRole('heading', { name: 'Frequently asked questions' }),
    ).toBeInViewport();
  }
  await footer.getByRole('link', { name: 'Get started' }).click();
  await expect(page.getByRole('heading', { name: 'Create an account' })).toBeVisible();
});

test('the FAQ and footer fit a narrow touchscreen', async ({ browser, baseURL }) => {
  const page = await browser.newPage({
    baseURL,
    hasTouch: true,
    viewport: { width: 320, height: 710 },
  });
  await page.goto('/#faq');
  const questions = page.locator('#faq details');
  for (const item of await questions.all()) {
    const summary = item.locator('summary');
    if (!(await item.evaluate((element) => element.hasAttribute('open')))) await summary.tap();
    await expect(item.locator('p')).toBeVisible();
    await expect(summary.locator('.lucide-minus')).toBeVisible();
    await expect(summary.locator('.lucide-plus')).toBeHidden();
    expect(await page.evaluate(() => document.body.scrollWidth)).toBe(320);
  }
  await page.getByRole('contentinfo').getByRole('link', { name: 'Log in' }).tap();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
  await page.close();
});

test('the footer opens the leaderboard after the network results arrive', async ({ page }) => {
  test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires the public subnet 713 snapshot');
  await page.clock.install();
  await page.setViewportSize({ width: 390, height: 700 });
  await page.goto('/#faq');
  await page.getByRole('contentinfo').getByRole('link', { name: 'Leaderboard' }).click();
  await expect(page.getByRole('heading', { name: 'Miner leaderboard' })).toBeInViewport({
    timeout: 15000,
  });
  const top = page.getByRole('heading', { name: 'Network', level: 1, exact: true });
  await top.scrollIntoViewIfNeeded();
  const refresh = page.waitForResponse((response) =>
    response.url().endsWith('/network/status.json'),
  );
  await page.clock.fastForward(60000);
  await (await refresh).finished();
  await expect(top).toBeInViewport();
});
