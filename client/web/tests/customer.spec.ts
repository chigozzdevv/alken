import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';

async function signup(page: Page, organization = 'Local test') {
  const email = randomUUID() + '@example.invalid';
  const password = randomUUID();
  await page.goto('/signup');
  await page.getByLabel('Organization').fill(organization);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  const signed = page.waitForResponse((r) => r.url().endsWith('/customer/auth/signup'));
  await page.getByRole('button', { name: 'Create account' }).click();
  const response = await signed;
  expect(response.status()).toBe(201);
  expect(response.headers()['cache-control']).toContain('no-store');
  expect(
    (await page.context().cookies()).some((c) => c.name === 'alken-session' && c.httpOnly),
  ).toBeTruthy();
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  return { email, password };
}

async function battery(page: Page, name = 'Battery A') {
  await page.getByRole('link', { name: 'View assets' }).click();
  await page.getByRole('link', { name: 'Add asset' }).click();
  await expect(page.getByRole('heading', { name: 'Site details' })).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: 'Market', exact: true })).toHaveCSS(
    'padding-right',
    '40px',
  );
  await page.getByLabel('Asset name').fill(name);
  await page.getByLabel('Battery power').fill('20');
  await page.getByLabel('Energy capacity').fill('40');
  await page.getByLabel('Round-trip efficiency').fill('86');
  await page.getByLabel('Wear cost').fill('4');
  await page.getByRole('button', { name: 'Register asset' }).click();
  await expect(page.getByRole('heading', { name })).toBeVisible();
}

test('create a private schedule, review its deadline and keep public participation opt-in', async ({
  page,
}) => {
  await signup(page);
  await battery(page);
  await page.getByRole('link', { name: 'Request schedule' }).click();
  const review = page.getByRole('button', { name: 'Review schedule' });
  await expect(page.getByLabel('Participation')).toHaveValue('private');
  await expect(page.getByLabel('Participation').locator('option[value="public"]')).toHaveCount(0);
  await page.getByText(/^Planning options/).click();
  await expect(page.getByLabel('Planner selection')).toHaveValue('automatic');
  await expect(page.getByLabel('Risk preference')).toHaveValue('balanced');
  await page.getByLabel('Starting battery energy').fill('20');
  await expect(page.getByText(/Submit by/)).toBeVisible();
  await expect(review).toBeDisabled();
  await page.getByLabel('Planner selection').selectOption('custom');
  await expect(review).toBeDisabled();
  await page.getByLabel('Risk preference').selectOption('aggressive');
  await page.getByText('Risk settings').click();
  await page.getByLabel(/Maximum historical loss/).fill('4.50');
  await page.getByLabel('Planner selection').selectOption('baseline');
  await expect(page.getByText(/No planner will receive/)).toBeVisible();
  await review.click();
  await expect(page.getByRole('dialog')).toContainText('20 MWh');
  await page.getByRole('button', { name: 'Back to edit' }).click();
  await expect(page.getByLabel('Starting battery energy')).toHaveValue('20');
  expect(await (await page.request.get('/customer/jobs')).json()).toEqual([]);
  await review.click();
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/[0-9a-f]{32}$/);
  const original = await page.request.get('/customer/jobs');
  const jobs = await original.json();
  expect(jobs).toMatchObject([{ visibility: 'private', delivery: 'pending' }]);
  const job = await page.request.get('/customer/jobs/' + jobs[0].job);
  expect((await job.json()).inputs).toEqual({
    state_basis: 'expected',
    start_energy_mwh: '20',
    authorized_planners: [],
  });
  await page.goto('/dashboard');
  await expect(page.getByRole('link', { name: 'View request' })).toHaveAttribute(
    'href',
    '/dashboard/schedules/' + jobs[0].job,
  );
  await expect(page.getByRole('heading', { name: 'Recent schedules' })).toHaveCount(0);
  await page.getByRole('link', { name: 'Schedules', exact: true }).click();
  const filters = page.getByRole('button', { name: /^Filters/ });
  await expect(filters).toHaveAttribute('aria-expanded', 'false');
  await filters.click();
  await page.getByLabel('Product').selectOption('real-time');
  await page.getByRole('button', { name: 'Apply filters' }).click();
  await expect(page.getByRole('heading', { name: 'No matches' })).toBeVisible();
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(page.getByRole('link', { name: /Battery A/ })).toBeVisible();
  await page.goto('/dashboard/schedules/new');
  await expect(page.getByText(/already has a private request/)).toBeVisible();
  await expect(page.getByLabel('Starting battery energy')).toHaveValue('20');
  await page.getByLabel('Participation').selectOption('recurring');
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Planner selection').selectOption('baseline');
  await page.getByLabel('Starting battery energy').fill('20');
  await review.click();
  await page.getByRole('button', { name: 'Save recurring schedule' }).click();
  await expect(page.getByRole('button', { name: 'Remove rule' })).toBeVisible();
  await page.getByRole('button', { name: 'Pause', exact: true }).click();
  await page.getByRole('button', { name: 'Confirm pause' }).click();
  await expect(page.getByRole('button', { name: 'Resume', exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Edit', exact: true }).click();
  await expect(page.getByLabel('Starting battery energy')).toHaveValue('20');
  await page.getByLabel('Starting battery energy').fill('19');
  await review.click();
  await page.getByRole('button', { name: 'Save and resume' }).click();
  await expect(page.getByRole('button', { name: 'Pause', exact: true })).toBeVisible();
  const removed = page.waitForResponse(
    (r) => r.request().method() === 'DELETE' && r.url().includes('/recurrences/'),
  );
  await page.getByRole('button', { name: 'Remove rule' }).click();
  await page.getByRole('button', { name: 'Confirm remove' }).click();
  expect((await removed).status()).toBe(200);
  await expect(page.getByRole('heading', { name: 'Recurring schedules' })).toHaveCount(0);
  expect(await (await page.request.get('/customer/jobs')).json()).toHaveLength(1);
});

test('private planner approval is scoped, reusable and revocable for automatic schedules', async ({
  page,
}) => {
  await signup(page);
  const discovery = await page.request.get('/customer/planners?risk_preference=balanced');
  expect(discovery.ok()).toBeTruthy();
  const rows =
    (await discovery.json()).find(
      (g: { market: string; template: string; mechanism: string }) =>
        g.market === 'caiso' && g.template === 'storage' && g.mechanism === 'day-ahead',
    )?.scores ?? [];
  const keys = rows.map((row: { hotkey: string }) => row.hotkey).sort();
  const zeroLoss = rows.filter(
    (row: { metrics: { worst_loss_per_mw: string } }) =>
      Number(row.metrics.worst_loss_per_mw) === 0,
  );
  test.skip(
    process.env.ALKEN_TEST_CUSTOMER !== '1' &&
      (!zeroLoss.length || zeroLoss.length === keys.length),
    'Run test:customer for isolated CAISO planner eligibility tests',
  );
  expect(zeroLoss.length).toBeGreaterThan(0);
  expect(zeroLoss.length).toBeLessThan(keys.length);
  await page.setViewportSize({ width: 390, height: 844 });
  await battery(page, 'Battery B');
  const other = new URL(page.url()).pathname.split('/').pop()!;
  await page.goto('/dashboard');
  await battery(page);
  const asset = new URL(page.url()).pathname.split('/').pop()!;
  const access = '/customer/assets/' + asset + '/planner-access/day-ahead';
  const saved = async () => (await (await page.request.get(access)).json()).planners;
  await page.getByRole('link', { name: 'Request schedule' }).click();
  await page.getByLabel('Product').selectOption('day-ahead');
  await page.getByLabel('Starting battery energy').fill('20');
  const submit = page.getByRole('button', { name: 'Review schedule' });
  await page.getByText('Review ' + keys.length + ' planners for approval').click();
  await expect(page.getByText(keys[0])).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(submit).toBeDisabled();
  expect(await saved()).toEqual([]);
  await page.getByRole('button', { name: /^Approve / }).click();
  await expect(page.getByText('Planner access saved.')).toBeVisible();
  expect(await saved()).toEqual(keys);
  await submit.click();
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/[0-9a-f]{32}$/);
  const id = new URL(page.url()).pathname.split('/').pop();
  const job = await page.request.get('/customer/jobs/' + id);
  expect((await job.json()).inputs).toEqual({
    state_basis: 'expected',
    start_energy_mwh: '20',
    planner_selection: 'automatic',
    risk_preference: 'balanced',
  });

  await page.goto('/dashboard/schedules/new');
  await page.getByLabel('Asset').selectOption(other);
  await expect(page.getByRole('button', { name: /^Approve / })).toBeVisible();
  await expect(submit).toBeDisabled();
  await page.getByLabel('Asset').selectOption(asset);
  await expect(page.getByText(/approved ·/)).toBeVisible();
  await page.getByLabel('Product').selectOption('real-time');
  await expect(page.getByRole('button', { name: 'Revoke automatic access' })).toHaveCount(0);
  if (process.env.ALKEN_TEST_CUSTOMER === '1') {
    await expect(page.getByRole('button', { name: 'Check again' })).toBeVisible();
    await expect(submit).toHaveCount(0);
    const input = page.getByLabel('Starting battery energy');
    await input.fill('17');
    const recheck = page.waitForResponse((r) => r.url().includes('/customer/planners?'));
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await recheck;
    await expect(input).toHaveValue('17');
    await page.getByRole('button', { name: 'Use historical prices' }).click();
    await expect(page.getByLabel('Planner selection')).toHaveValue('baseline');
  }
  await page.getByLabel('Product').selectOption('day-ahead');
  await expect(page.getByLabel('Planner selection')).toHaveValue('automatic');
  await expect(page.getByText(/approved ·/)).toBeVisible();
  await page.getByLabel('Participation').selectOption('recurring');
  await page.getByLabel('Starting battery energy').fill('20');
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Risk preference').selectOption('conservative');
  await page.getByText('Risk settings').click();
  await page.getByLabel(/Maximum historical loss/).fill('0');
  page.on('dialog', (dialog) => dialog.accept());
  await page.getByRole('button', { name: /^Replace list/ }).click();
  await expect(page.getByText('Planner access saved.')).toBeVisible();
  expect(await saved()).toEqual(zeroLoss.map((row: { hotkey: string }) => row.hotkey).sort());
  await submit.click();
  await page.getByRole('button', { name: 'Save recurring schedule' }).click();
  await expect(page.getByRole('button', { name: 'Remove rule' })).toBeVisible();
  const rules = await page.request.get('/customer/recurrences');
  expect((await rules.json())[0].inputs).toEqual({
    state_basis: 'expected',
    start_energy_mwh: '20',
    planner_selection: 'automatic',
    risk_preference: 'conservative',
    max_loss_per_mw: '0',
  });

  await page.goto('/dashboard/schedules/new');
  await page.getByLabel('Product').selectOption('day-ahead');
  await page.getByRole('button', { name: 'Revoke automatic access' }).click();
  await expect(page.getByText('Automatic access revoked.')).toBeVisible();
  await expect(submit).toBeDisabled();
  expect(await saved()).toEqual([]);
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Planner selection').selectOption('custom');
  const choice = page.getByRole('checkbox').first();
  await choice.check();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByLabel('Risk preference').selectOption('aggressive');
  await expect(choice).not.toBeChecked();
  await expect(submit).toBeDisabled();
  await choice.check();
  const key = await choice.inputValue();
  await page.getByLabel('Starting battery energy').fill('15');
  await submit.click();
  await expect(page.getByRole('dialog')).toContainText('Replacing your private request');
  await page.getByRole('button', { name: 'Replace schedule' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/[0-9a-f]{32}$/);
  const revision = await page.request.get('/customer/jobs/' + id);
  expect((await revision.json()).inputs).toEqual({
    state_basis: 'expected',
    start_energy_mwh: '15',
    authorized_planners: [key],
    risk_preference: 'aggressive',
  });
  expect(await saved()).toEqual([]);
});

test('a sign-out revokes access and another account has no access to the asset', async ({
  page,
}) => {
  const { email, password } = await signup(page);
  await battery(page);
  const asset = new URL(page.url()).pathname.split('/').pop();
  await page.getByRole('link', { name: 'Integrations' }).click();
  await page.getByLabel('Key name').fill('Integration');
  await page.getByRole('button', { name: 'Create key' }).click();
  await expect(page.getByText(/Save this key now/)).toBeVisible();
  page.on('dialog', (dialog) => dialog.accept());
  await page.getByRole('button', { name: 'Revoke' }).click();
  await expect(page.getByText('Key revoked.')).toBeVisible();
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  expect((await page.request.get('/customer/assets')).status()).toBe(401);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  expect((await page.request.get('/customer/assets/' + asset)).status()).toBe(200);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  await signup(page);
  expect((await page.request.get('/customer/assets/' + asset)).status()).toBe(404);
});

test('sign in with email and switch organizations by name without mixing access', async ({
  page,
}) => {
  const switcher = page.getByRole('combobox', { name: 'Switch organization' });
  const logOut = page.getByRole('button', { name: 'Log out' });
  const addAsset = page.getByRole('link', { name: 'Add asset' });
  const invited = 'North Valley Energy';
  const home = 'Lakeview Storage';
  test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated email inbox');
  const { email, password } = await signup(page, home);
  await logOut.click();
  await page.waitForURL('**/login');
  await signup(page, invited);
  await expect(switcher).toHaveCount(0);
  await battery(page, 'North battery');
  const asset = new URL(page.url()).pathname.split('/').pop();
  const { invitationLink } = await import('./invitation');
  const link = await invitationLink(page, email);
  await logOut.click();
  await page.waitForURL('**/login');
  await page.goto(link);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Accept invitation' }).click();
  await page.waitForURL('**/dashboard');
  await expect(page.locator('.workspace-profile span')).toHaveText('viewer');
  await expect(switcher).toHaveCount(0);
  await page.goto('/dashboard/settings#organization');
  await expect(switcher.locator('option:checked')).toHaveText(invited);
  await page.goto('/dashboard/assets');
  await expect(page.getByText('North battery')).toBeVisible();
  await expect(addAsset).toHaveCount(0);
  await logOut.click();
  await page.waitForURL('**/login');
  await expect(page.locator('form input')).toHaveCount(2);
  await expect(page.getByText(/organization/i)).toHaveCount(0);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(switcher).toHaveCount(0);
  await expect(page.locator('.workspace-profile span')).toHaveText('viewer');
  await page.goto('/dashboard/settings#organization');
  await expect(switcher.locator('option:checked')).toHaveText(invited);
  await expect(page.getByRole('link', { name: 'Team' })).toHaveCount(0);
  await switcher.selectOption({ label: home });
  await page.getByRole('link', { name: 'View assets' }).click();
  await expect(addAsset).toBeVisible();
  const otherTab = await page.context().newPage();
  await otherTab.goto('/dashboard/settings#organization');
  await expect(otherTab.getByLabel('Organization name')).toHaveValue(home);
  await expect(otherTab.locator('main')).not.toContainText(/org_|organization ID/i);
  const session = await page.request.get('/customer/auth/session');
  const oldScope = session.headers()['x-alken-workspace'];
  expect(oldScope).toBeTruthy();
  await page.goto('/dashboard/settings#organization');
  await switcher.selectOption({ label: invited });
  await expect(page.locator('.workspace-profile span')).toHaveText('viewer');
  await expect(addAsset).toHaveCount(0);
  await expect(otherTab.locator('.workspace-profile span')).toHaveText('viewer');
  await expect(otherTab.getByLabel('Organization name')).toHaveCount(0);
  await otherTab.close();
  await page.goto('/dashboard/assets');
  await expect(page.getByText('North battery')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/dashboard/settings#organization');
  await switcher.scrollIntoViewIfNeeded();
  await expect(switcher).toBeInViewport();
  await switcher.selectOption({ label: home });
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(switcher).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  expect((await page.request.get('/customer/assets/' + asset)).status()).toBe(404);
  const stale = await page.request.put('/customer/organization', {
    headers: {
      origin: new URL(page.url()).origin,
      'x-alken-client': 'web',
      'x-alken-workspace': oldScope,
    },
    data: { name: 'Wrong workspace' },
  });
  expect(stale.status()).toBe(409);
  await page.goto('/dashboard/settings#organization');
  await expect(switcher.locator('option:checked')).toHaveText(home);
  const target = await switcher.getByRole('option', { name: invited }).getAttribute('value');
  const switched = await page.request.post('/customer/auth/switch', {
    headers: { origin: new URL(page.url()).origin, 'x-alken-client': 'web' },
    data: { organization: target },
  });
  expect(switched.status()).toBe(200);
  expect(await switched.json()).not.toHaveProperty('token');
  expect(switched.headers()['set-cookie']).toContain('HttpOnly');
});

test('historical prices and replay use the same CAISO revision and create no job', async ({
  page,
}) => {
  const day = process.env.ALKEN_REPLAY_DAY;
  test.skip(!day, 'Requires an archived operating day with prior history');
  await signup(page);
  await battery(page);
  await page.getByRole('link', { name: 'Test a past day' }).click();
  await page.getByLabel(/Operating day/).fill(day!);
  await expect(page.getByLabel('Planner selection')).toHaveCount(0);
  await expect(page.getByLabel('Risk preference')).toHaveCount(0);
  await page.getByLabel('Starting battery energy').fill('20');
  const replay = page.waitForResponse((r) => r.url().endsWith('/customer/replay/assets'));
  await page.getByRole('button', { name: 'Run replay' }).click();
  await expect(page.getByText(/Modeled outcome/)).toBeVisible({ timeout: 35000 });
  const digest = (await (await replay).json()).source_manifest.price.digest;
  expect(digest).toMatch(/^[a-f0-9]{64}$/);
  await expect(page.locator('main')).not.toContainText(digest);
  expect(await (await page.request.get('/customer/jobs')).json()).toEqual([]);
  await page.getByRole('link', { name: 'Market prices' }).click();
  await expect(page.getByRole('heading', { name: 'Market prices' })).toBeVisible();
  await page.getByLabel('Product').selectOption('day-ahead');
  await page.getByLabel('Operating day').fill(day!);
  const report = await page.request.get('/customer/markets/caiso/prices/' + day + '/day-ahead');
  expect((await report.json()).source.digest).toBe(digest);
  await expect(page.getByRole('slider')).toBeVisible();
  await expect(page.locator('main')).not.toContainText(digest);
});

test('two open drafts cannot silently replace a newer one-day request', async ({ page }) => {
  await signup(page);
  await battery(page);
  await page.getByRole('link', { name: 'Request schedule' }).click();
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Planner selection').selectOption('baseline');
  await page.getByLabel('Starting battery energy').fill('12');
  await page.getByRole('button', { name: 'Review schedule' }).click();
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await page.getByRole('link', { name: 'Review request' }).click();
  const second = await page.context().newPage();
  await expect(page.getByLabel('Starting battery energy')).toHaveValue('12');
  await second.goto(page.url());
  for (const [tab, value] of [
    [page, '16'],
    [second, '18'],
  ] as const) {
    await expect(tab.getByLabel('Starting battery energy')).toHaveValue('12');
    await tab.getByLabel('Starting battery energy').fill(value);
    await tab.getByRole('button', { name: 'Review schedule' }).click();
    await expect(tab.getByRole('dialog')).toContainText('12 MWh');
    await expect(tab.getByRole('dialog')).toContainText(value + ' MWh');
  }
  await page.getByRole('button', { name: 'Replace schedule' }).click();
  await expect(page).toHaveURL(/schedules\/[0-9a-f]{32}$/);
  await second.getByRole('button', { name: 'Replace schedule' }).click();
  await expect(second.getByRole('dialog')).toContainText('This schedule changed');
  await second.getByRole('button', { name: 'Reload latest details' }).click();
  await expect(second.getByLabel('Starting battery energy')).toHaveValue('16');
  expect(await (await page.request.get('/customer/jobs')).json()).toHaveLength(1);
});
