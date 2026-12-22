import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { invitationLink } from './invitation';

test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated customer service');

test('a new invitee joins the intended team without creating a workspace', async ({ page }) => {
  const email = randomUUID() + '@example.invalid';
  const password = randomUUID().slice(0, 8);
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Wind farm');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.waitForURL('**/dashboard');
  const url = await invitationLink(page, email);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  await page.goto(url);
  await expect(page.getByRole('heading', { name: 'Join Wind farm' })).toBeVisible();
  await expect(page).toHaveURL('/join');
  await expect(page.getByLabel('Organization')).toHaveCount(0);
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(
    new URL(url).hash.slice(7),
  );
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Accept invitation' }).click();
  await page.waitForURL('**/dashboard');
  const session = await (await page.request.get('/customer/auth/session')).json();
  expect(session.organizations).toMatchObject([{ name: 'Wind farm', role: 'viewer' }]);
  await expect(page.getByRole('link', { name: 'Integrations' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  const target = '/dashboard/schedules?workspace=' + session.org;
  await page.goto(target);
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(new URL(target, page.url()).href);
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  await page.goto('/login?next=' + encodeURIComponent('//example.invalid'));
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(new URL('/dashboard', page.url()).href);
});

test('slow sign-in waits for the interactive form before accepting credentials', async ({
  page,
}) => {
  let resume!: () => void;
  const paused = new Promise<void>((resolve) => {
    resume = resolve;
  });
  await page.route('**/_next/static/**/*.js*', async (route) => {
    await paused;
    await route.continue();
  });
  try {
    await page.goto('/login', { waitUntil: 'commit' });
    await expect(page.getByLabel('Password')).toBeDisabled();
    await expect(page.getByRole('button', { name: 'Log in' })).toBeDisabled();
  } finally {
    resume();
  }
  await expect(page.getByLabel('Password')).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Log in' })).toBeEnabled();
});
