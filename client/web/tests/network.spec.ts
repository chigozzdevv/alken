import { expect, test } from '@playwright/test';
import schedules from '../features/landing/schedules.json' with { type: 'json' };

test.skip(!process.env.ALKEN_VERIFY_NETWORK, 'Requires the public subnet 713 snapshot');

test('coverage and both leaderboards reflect the same finalized snapshot', async ({
  page,
}, info) => {
  const response = page.waitForResponse((r) => r.url().endsWith('/network/status.json'));
  await page.goto('/network/index.html');
  const { scores, leaderboard, height, participants } = await (await response).json();
  await expect(page.locator('#block')).toContainText(height.toLocaleString('en-US'));
  await expect(page.locator('#agreement')).toContainText(`${scores.matched} of ${scores.due}`);
  await expect(page.getByRole('link', { name: 'Scoring rules' })).toHaveAttribute(
    'href',
    'https://alken.web.app/docs/architecture/scoring',
  );
  for (const [market, total] of Object.entries(scores.markets)) {
    const row = page.locator('#progress tr').filter({ hasText: market.toUpperCase() });
    await expect(row.locator('td').last()).toHaveText(String(total));
    const counts = await row.locator('td:not(:last-child)').allTextContents();
    expect(counts.reduce((sum, count) => sum + Number(count), 0)).toEqual(total);
  }
  for (const width of [1440, 1024, 820, 768, 390, 320]) {
    await page.setViewportSize({ width, height: width < 768 ? 844 : 900 });
    await expect(page.locator('#coverage')).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toEqual(width);
    expect(
      await page.locator('.tablewrap').evaluate((el) => el.scrollWidth <= el.clientWidth),
    ).toBe(true);
    if (process.env.ALKEN_NETWORK_SHOTS) {
      await page.screenshot({ path: info.outputPath(`network-${width}.png`), fullPage: true });
    }
  }
  const views = page.getByRole('navigation', { name: 'Network views' });
  await views.getByText('Participants').click();
  await expect(page.locator('#members tr')).toHaveCount(participants.length);
  await views.getByText('Leaderboard').click();
  await page.getByRole('button', { name: 'Details for Forecast' }).click();
  await expect(
    page
      .locator('#ranking tr')
      .filter({ has: page.getByRole('button', { name: 'Details for Forecast' }) })
      .first()
      .locator('td')
      .last(),
  ).toBeVisible();
  await page.setViewportSize({ width: 1280, height: 850 });
  await expect(page.getByRole('columnheader', { name: 'Public ranking' })).toBeVisible();
  for (const product of ['real-time', 'day-ahead']) {
    const button = page.locator(`[data-product="${product}"]`);
    await button.click();
    await expect(button).toHaveAttribute('aria-pressed', 'true');
    const rows = page.locator('#ranking tr');
    await expect(rows).toHaveCount(leaderboard[product].rows.length);
    for (const [index, row] of leaderboard[product].rows.entries()) {
      await expect(rows.nth(index)).toContainText(`UID ${row.uid}`);
      const score = row.score?.toLocaleString('en-US', {
        minimumFractionDigits: 4,
        maximumFractionDigits: 4,
      });
      await expect(rows.nth(index).locator('.score')).toHaveText(score ?? '—');
    }
  }
});

test('a linked certificate opens directly and filters switch the visible assets', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 720 });
  const { scenario, certificate } = schedules.storage;
  await page.goto('/network/index.html?scenario=' + scenario);
  const result = page.locator('.case-values').filter({ hasText: certificate });
  await expect(result).toBeInViewport({ timeout: 20000 });
  await expect(result).toContainText('Forecast');
  const day = page.getByRole('combobox', { name: 'Operating day' });
  await expect(day).toHaveValue(scenario.split('/')[0]);
  const market = page.getByRole('combobox', { name: 'Market and product' });
  await market.selectOption('2026-12-16/day-ahead-2/miso');
  await expect(result).toHaveCount(0);
  await expect(page.locator('#cases .case')).toHaveCount(6);
  await day.selectOption('2026-12-17');
  await expect(market).toHaveValue(/^2026-12-17\//);
  await page.getByRole('navigation', { name: 'Network views' }).getByText('Participants').click();
  const details = page.getByRole('button', { name: 'Details for Validator 1' });
  await details.click();
  await expect(details).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('#members tr').first().locator('td').last()).toBeVisible();
});

test('an unavailable result link never substitutes an unrelated result', async ({ page }) => {
  await page.goto('/network/index.html?scenario=missing');
  await expect(page.locator('#origin')).toContainText('linked scenario is unavailable', {
    timeout: 20000,
  });
  await expect(page.locator('#cases .case')).toHaveCount(0);
  await page.getByRole('combobox', { name: 'Operating day' }).selectOption('2026-12-16');
  await expect(page.getByRole('combobox', { name: 'Market and product' })).toBeEnabled();
  await expect(page.locator('#cases .case')).toHaveCount(6);
});

test('a failed update retains the last results and offers a retry', async ({ page }) => {
  await page.clock.install();
  await page.goto('/network/index.html#leaderboard');
  await expect(page.getByRole('heading', { name: 'Miner leaderboard' })).toBeInViewport({
    timeout: 20000,
  });
  await page.getByRole('button', { name: 'Real-time' }).click();
  const snapshot = await page.locator('#ranking').innerText();
  await page.route('**/network/status.json', (route) => route.abort());
  await page.clock.fastForward(60000);
  await expect(page.getByRole('status')).toContainText('Update unavailable');
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible();
  expect(await page.locator('#ranking').innerText()).toEqual(snapshot);
  await page.unroute('**/network/status.json');
  await page.getByRole('button', { name: 'Retry' }).click();
  await expect(page.locator('#fresh')).not.toContainText('Update unavailable');
  await expect(page.getByRole('button', { name: 'Real-time' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
});
