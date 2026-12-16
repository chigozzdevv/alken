import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';

async function signup(page: Page) {
  const email = randomUUID() + '@example.invalid';
  const password = randomUUID();
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Local test');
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
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  return { email, password };
}

async function battery(page: Page) {
  await page.getByRole('link', { name: 'Add asset' }).click();
  await page.getByLabel('Asset name').fill('Battery A');
  await page.getByLabel('Battery power').fill('20');
  await page.getByLabel('Energy capacity').fill('40');
  await page.getByLabel('Round-trip efficiency').fill('86');
  await page.getByLabel('Wear cost').fill('4');
  await page.getByRole('button', { name: 'Register asset' }).click();
  await expect(page.getByRole('heading', { name: 'Battery A' })).toBeVisible();
}

test('create a private schedule, review its deadline and keep public participation opt-in', async ({
  page,
}) => {
  await signup(page);
  await battery(page);
  await page.getByRole('link', { name: 'Request schedule' }).click();
  await expect(page.getByLabel('Participation')).toHaveValue('private');
  await page.getByLabel('Starting battery energy').fill('20');
  await expect(page.getByText(/Input cutoff/)).toBeVisible();
  await page.getByLabel('Participation').selectOption('public');
  await expect(page.getByRole('checkbox')).not.toBeChecked();
  await page.getByRole('button', { name: 'Enter public competition' }).click();
  await expect(page.getByRole('checkbox')).toBeFocused();
  await page.getByLabel('Participation').selectOption('private');
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await expect(page.getByText('Input deadline')).toBeVisible();
  const original = await page.request.get('/customer/jobs');
  expect(await original.json()).toMatchObject([{ visibility: 'private', delivery: 'pending' }]);
  await page.goto('/dashboard/schedules/new');
  await page.getByLabel('Participation').selectOption('recurring');
  await page.getByLabel('Starting battery energy').fill('20');
  await page.getByRole('button', { name: 'Save recurring schedule' }).click();
  await expect(page.getByRole('button', { name: 'Remove rule' })).toBeVisible();
  page.on('dialog', (dialog) => dialog.accept());
  await page.getByRole('button', { name: 'Remove rule' }).click();
  await expect(page.getByText('No recurring rules.')).toBeVisible();
  expect(await (await page.request.get('/customer/jobs')).json()).toHaveLength(1);
});

test('a sign-out revokes access and another account has no access to the asset', async ({ page }) => {
  const { email, password } = await signup(page);
  await battery(page);
  const asset = new URL(page.url()).pathname.split('/').pop();
  await page.getByRole('link', { name: 'Settings' }).click();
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
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  expect((await page.request.get('/customer/assets/' + asset)).status()).toBe(200);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  await signup(page);
  expect((await page.request.get('/customer/assets/' + asset)).status()).toBe(404);
});

test('historical prices and replay use the same CAISO revision and create no job', async ({ page }) => {
  const day = process.env.ALKEN_REPLAY_DAY;
  test.skip(!day, 'Requires an archived operating day with prior history');
  await signup(page);
  await battery(page);
  await page.getByRole('link', { name: 'Test a past day' }).click();
  await page.getByLabel(/Operating day/).fill(day!);
  await page.getByLabel('Starting battery energy').fill('20');
  await page.getByRole('button', { name: 'Run replay' }).click();
  await expect(page.getByText(/Modeled outcome/)).toBeVisible({ timeout: 35000 });
  const digest = await page.getByText(/Price revision/).innerText();
  expect(await (await page.request.get('/customer/jobs')).json()).toEqual([]);
  await page.getByRole('link', { name: 'Market prices' }).click();
  await expect(page.getByRole('heading', { name: 'Market prices' })).toBeVisible();
  await page.getByLabel('Product').selectOption('day-ahead');
  await page.getByLabel('Operating day').fill(day!);
  await expect(page.getByText(digest)).toBeVisible();
});
