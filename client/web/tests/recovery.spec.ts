import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated customer service');

async function signup(page: Page) {
  const email = randomUUID() + '@example.invalid';
  const password = randomUUID();
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Test plant');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  const code = await readCode(page);
  expect(page.url()).not.toContain(code);
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(
    code,
  );
  return { email, password, code };
}

async function readCode(page: Page) {
  const panel = page.getByRole('region', { name: 'Account recovery' });
  await expect(panel.locator('code')).toHaveCount(0);
  await panel.getByRole('button', { name: 'Show code' }).click();
  return panel.locator('code').innerText();
}

test('reset signs out the account and issues a new code once', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const { email, code } = await signup(page);
  await page.getByRole('button', { name: 'Dismiss recovery code' }).click();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Account recovery' })).toHaveCount(0);
  await page.goto('/login');
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  const password = randomUUID();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Recovery code').fill(code);
  await page.getByLabel('New password').fill(password);
  await page.getByLabel('Confirm password').fill(randomUUID());
  const reset = page.getByRole('button', { name: 'Reset password' });
  await reset.click();
  await expect(page.locator('main').getByRole('alert')).toContainText('match');
  await page.getByLabel('Confirm password').fill(password);
  await reset.click();
  await expect(page.getByRole('heading', { name: 'Password updated' })).toBeVisible();
  expect((await page.request.get('/customer/auth/session')).status()).toBe(401);
  expect(await readCode(page)).not.toBe(code);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole('link', { name: 'Log in' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Account recovery' })).toHaveCount(0);
});

test('a replacement requires the current password and invalidates the original code', async ({
  page,
}) => {
  const { email, password, code } = await signup(page);
  await page.getByRole('link', { name: 'Settings' }).click();
  const current = page.getByLabel('Current password');
  const generate = page.getByRole('button', { name: 'Create recovery code' });
  await current.fill(randomUUID());
  await generate.click();
  await expect(page.locator('main').getByRole('alert')).toContainText('invalid credentials');
  await current.fill(password);
  await generate.click();
  const replacement = await readCode(page);
  expect(replacement).not.toBe(code);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  const next = randomUUID();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Recovery code').fill(code);
  await page.getByLabel('New password').fill(next);
  await page.getByLabel('Confirm password').fill(next);
  const submit = page.getByRole('button', { name: 'Reset password' });
  await submit.click();
  await expect(page.locator('main').getByRole('alert')).toContainText('Invalid email or recovery code.');
  await page.getByLabel('Recovery code').fill(replacement);
  await submit.click();
  await expect(page.getByRole('heading', { name: 'Password updated' })).toBeVisible();
});
