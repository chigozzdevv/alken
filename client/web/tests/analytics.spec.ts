import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { intervalClock, hourlyExtremes } from '../features/schedules/intervals';
import { operatingWindows, exportPlan } from '../features/schedules/windows';
import { gainInCents, performance } from '../features/schedules/performance';

test('market clocks distinguish repeated hours and skip missing hours', () => {
  const fall = intervalClock('2026-11-01T07:00:00Z', 60, 'America/Los_Angeles');
  expect(fall.range(1)).toBe('01:00 UTC-7 – 01:00 UTC-8');
  expect(fall.tick(25)).toBe('00:00');
  const spring = intervalClock('2026-03-08T08:00:00Z', 5, 'America/Los_Angeles');
  expect(spring.range(23)).toBe('01:55 UTC-8 – 03:00 UTC-7');
  expect(spring.tick(276)).toBe('00:00');
  const fixed = intervalClock('2026-03-08T05:00:00Z', 5, 'Etc/GMT+5');
  expect(fixed.local(24)).toBe('02:00 UTC-5');
});

test('one-hour averages include negative prices and never cross the end of the day', () => {
  expect(hourlyExtremes([30, -5, -15, 40, 50], 30)).toEqual({
    length: 2,
    low: { index: 1, price: -10 },
    high: { index: 3, price: 45 },
  });
  expect(hourlyExtremes([15, 25], 5)).toBeNull();
});

test('modeled changes keep losses, exclude pending comparisons and separate currencies', () => {
  const row = {
    profit: '-49.995',
    baseline_profit: '-50',
    settlement: 'settled',
    comparisons: { baseline: 'ready', hindsight: 'pending' },
    currency: 'USD',
  };
  expect(gainInCents(row)).toBe(1);
  expect(gainInCents({ ...row, profit: '-50.005' })).toBe(-1);
  const { compared, totals } = performance([
    row,
    { ...row, profit: '-50' },
    { ...row, profit: '-55' },
    { ...row, profit: '0', currency: 'CAD' },
    { ...row, settlement: 'void' },
    { ...row, baseline_profit: null },
    { ...row, comparisons: { baseline: 'pending', hindsight: 'ready' } },
  ]);
  expect(compared).toBe(4);
  expect(totals.get('USD')).toEqual({ cents: -499, higher: 1, lower: 1, equal: 1 });
  expect(totals.get('CAD')).toEqual({ cents: 5000, higher: 1, lower: 0, equal: 0 });
});

test('inspect a real archived day by keyboard and read each price on mobile', async ({ page }) => {
  const day = process.env.ALKEN_REPLAY_DAY;
  test.skip(!day || process.env.ALKEN_TEST_CUSTOMER !== '1', 'Needs the isolated archive and API');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Analytics test');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.getByRole('button', { name: 'Menu' }).click();
  await page.getByRole('link', { name: 'Market prices', exact: true }).click();
  await page.getByLabel('Product').selectOption('day-ahead');
  await page.getByLabel('Operating day').fill(day!);
  await page.goto('/dashboard/markets?market=caiso&product=day-ahead&day=' + day);
  await expect(page.getByLabel('Product')).toHaveValue('day-ahead');
  await expect(page.getByLabel('Operating day')).toHaveValue(day!);
  const data = await page.request.get('/customer/markets/caiso/prices/' + day + '/day-ahead');
  expect(data.ok()).toBe(true);
  const report = await data.json();
  await expect(page.locator('main')).not.toContainText(report.source.digest);
  const slider = page.getByRole('slider', { name: /Wholesale price · USD\/MWh/ });
  await slider.click({ position: { x: 1, y: 36 } });
  await expect(slider).toHaveValue('0');
  await slider.press('ArrowRight');
  await expect(slider).toHaveValue('1');
  await expect(slider).toBeFocused();
  await expect(slider).toHaveCSS('outline-style', 'solid');
  await slider.press('End');
  await expect(slider).toHaveValue(String(report.prices.length - 1));
  await expect(slider).toHaveAttribute('aria-valuetext', /23:00 – 00:00 UTC-\d · .*\/MWh/);
  await page.getByText(/intervals · 60 minutes each/).click();
  const table = page.getByRole('region', { name: 'Interval details' });
  await expect(table.getByRole('rowheader')).toHaveCount(report.prices.length);
  await expect(table.getByRole('cell').first()).toHaveText(String(Number(report.prices[0])));
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('schedule windows and CSV keep requests separate from the modeled battery action', () => {
  const start = '2026-11-01T08:00:00Z';
  const plan = { battery_mw: ['-2', '-2'], output_share: ['1', '1'] };
  expect(operatingWindows(plan)).toEqual([
    { start: 0, count: 2, label: 'Request: Charge 2 MW · Use 100% of generation' },
  ]);
  expect(operatingWindows({ net_mw: ['0', '1.5', '1.5'] }).map((w) => w.label)).toEqual([
    'Idle',
    'Discharge 1.5 MW',
  ]);
  expect(operatingWindows({ load_mw: ['0.34'] })[0].label).toBe('Load 0.34 MW');
  const csv = exportPlan(plan, start, 60, { battery_mw: ['0', '-1'], export_mw: ['0', '0'] });
  expect(csv.split('\r\n')).toEqual([
    'start_utc,end_utc,requested_battery_mw,output_share,modeled_battery_mw,modeled_export_mw',
    '2026-11-01T08:00:00.000Z,2026-11-01T09:00:00.000Z,-2,1,0,0',
    '2026-11-01T09:00:00.000Z,2026-11-01T10:00:00.000Z,-2,1,-1,0',
  ]);
});
