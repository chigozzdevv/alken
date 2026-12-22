import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { existsSync, readFileSync, rmSync } from 'node:fs';

test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated customer service');

const mailbox = process.env.ALKEN_TEST_MAILBOX!;
test.afterAll(() => {
  if (mailbox) rmSync(mailbox, { force: true });
});

async function signup(page: Page, name?: string) {
  const email = randomUUID() + '@example.invalid';
  await page.goto('/signup');
  if (name) await page.getByLabel('Full name').fill(name);
  await page.getByLabel('Organization').fill('Test plant');
  await page.getByLabel('Email').fill(email);
  const password = page.getByLabel('Password');
  await expect(password).toHaveAttribute('minlength', '8');
  await password.fill(randomUUID().slice(0, 8));
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.waitForURL('**/dashboard');
  return email;
}

async function deliveredLink(email: string) {
  let link = '';
  await expect.poll(() => {
    if (!existsSync(mailbox)) return false;
    for (const line of readFileSync(mailbox, 'utf8').split('\n').slice(0, -1)) {
      const message = JSON.parse(line);
      if (message.to === email) link = message.url;
    }
    return !!link;
  }, { timeout: 10000 }).toBe(true);
  return link;
}

async function openLink(page: Page, link: string) {
  const url = new URL(link);
  expect(url.origin).toBe(new URL(page.url()).origin);
  const token = new URLSearchParams(url.hash.slice(1)).get('token')!;
  const response = await page.goto(link);
  expect(response?.url()).toBe(url.origin + '/recover?action=reset');
  await expect(page.getByLabel('New password')).toBeVisible();
  await expect(page.getByText('Use at least 8 characters.')).toBeVisible();
  await expect(page).toHaveURL(url.origin + '/recover');
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(token);
  expect(await page.content()).not.toContain(token);
}

test('the email link changes the password once and signs out the account', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const email = await signup(page);
  await page.goto('/login');
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
  const link = await deliveredLink(email);
  await openLink(page, link);
  const password = randomUUID().slice(0, 8);
  await expect(page.getByLabel('New password')).toHaveAttribute('minlength', '8');
  await expect(page.getByLabel('Confirm password')).toHaveAttribute('minlength', '8');
  await page.getByLabel('New password').fill(password);
  await page.getByLabel('Confirm password').fill(randomUUID());
  const reset = page.getByRole('button', { name: 'Reset password' });
  await reset.click();
  await expect(page.locator('main').getByRole('alert')).toContainText('match');
  await page.getByLabel('Confirm password').fill(password);
  await reset.click();
  await expect(page.getByRole('heading', { name: 'Password updated' })).toBeVisible();
  expect((await page.request.get('/customer/auth/session')).status()).toBe(401);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole('link', { name: 'Log in' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await page.waitForURL('**/dashboard');
  await openLink(page, link);
  await page.getByLabel('New password').fill(password);
  await page.getByLabel('Confirm password').fill(password);
  await reset.click();
  await expect(page.locator('main').getByRole('alert')).toContainText('invalid or has expired');
  await page.getByRole('link', { name: 'Request a new link' }).click();
  await expect(page.getByLabel('Email')).toBeVisible();
});

test('the profile name appears in navigation and Settings sends an email reset link', async ({
  page,
}) => {
  const email = await signup(page, 'Amina Adams');
  const header = page.locator('.workspace-body header');
  await expect(header).toContainText('Amina Adams');
  await page.goto('/dashboard/settings');
  const name = page.getByLabel('Full name');
  await expect(name).toHaveValue('Amina Adams');
  await name.fill('Amina Bello');
  await page.getByRole('button', { name: 'Save profile' }).click();
  await expect(header).toContainText('Amina Bello');
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByText(/Check your email for a password reset link/)).toBeVisible();
  await openLink(page, await deliveredLink(email));
});

test('incomplete links and unknown email addresses can return to login', async ({ page }) => {
  await page.goto('/recover#token=truncated');
  await expect(page.locator('main').getByRole('alert')).toContainText('incomplete');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByRole('button', { name: 'Send reset link' }).click();
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible();
  await page.getByRole('link', { name: 'Back to login' }).click();
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible();
});
