import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { existsSync, readFileSync, rmSync } from 'node:fs';

test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated customer service');

const mailbox = process.env.ALKEN_TEST_MAILBOX!;
test.afterAll(() => {
  if (mailbox) rmSync(mailbox, { force: true });
});

async function signup(page: Page) {
  const email = randomUUID() + '@example.invalid';
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Battery operations');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.waitForURL('**/dashboard');
  await page.goto('/dashboard/notifications');
  return email;
}

async function status(page: Page) {
  const response = await page.request.get('/customer/notifications/email');
  expect(response.ok()).toBe(true);
  return (await response.json()).status;
}

async function enable(page: Page, email: string) {
  await page.getByRole('button', { name: 'Enable email' }).click();
  await expect(page.getByText(/Check your email/)).toBeVisible();
  let link = '';
  await expect
    .poll(
      () => {
        if (!existsSync(mailbox)) return false;
        for (const line of readFileSync(mailbox, 'utf8').split('\n').slice(0, -1)) {
          const message = JSON.parse(line);
          if (message.to === email && message.url?.includes('/confirm-notifications#'))
            link = message.url;
        }
        return !!link;
      },
      { timeout: 10000 },
    )
    .toBe(true);
  expect(new URL(link).origin).toBe(new URL(page.url()).origin);
  return link;
}

test('email stays off until explicit confirmation and can be turned off again', async ({
  page,
  browser,
}) => {
  const email = await signup(page);
  expect(await status(page)).toBe('off');
  const link = await enable(page, email);
  const token = new URL(link).hash.slice('#token='.length);
  const guest = await browser.newPage({ viewport: { width: 390, height: 844 } });
  try {
    let confirmations = 0;
    guest.on('request', (request) => {
      if (request.url().endsWith('/customer/notifications/confirm')) confirmations++;
    });
    await guest.goto(link);
    const confirm = guest.getByRole('button', { name: 'Confirm email' });
    await expect(confirm).toBeVisible();
    await expect(guest).toHaveURL(new URL(link).origin + '/confirm-notifications');
    expect(await guest.content()).not.toContain(token);
    expect(
      await guest.evaluate(() => JSON.stringify([localStorage, sessionStorage])),
    ).not.toContain(token);
    expect(await status(page)).toBe('pending');
    expect(confirmations).toBe(0);
    await confirm.click();
    await expect(guest.getByRole('heading', { name: 'Email notifications enabled' })).toBeVisible();
    await expect(guest.getByRole('link', { name: 'Back to notifications' })).toHaveAttribute(
      'href',
      '/dashboard/notifications',
    );
    expect(confirmations).toBe(1);
    expect(await status(page)).toBe('on');
    await page.reload();
    await page.getByRole('button', { name: 'Turn off email' }).click();
    await expect(page.getByRole('button', { name: 'Enable email' })).toBeVisible();
    expect(await status(page)).toBe('off');
    await guest.goto(link);
    await confirm.click();
    await expect(guest.locator('main').getByRole('alert')).toContainText('invalid or has expired');
    expect(await status(page)).toBe('off');
  } finally {
    await guest.close();
  }
});

test('cancelled or incomplete links cannot enable notifications', async ({ page }) => {
  const email = await signup(page);
  const link = await enable(page, email);
  await page.getByRole('button', { name: 'Cancel request' }).click();
  await expect(page.getByRole('button', { name: 'Enable email' })).toBeVisible();
  await page.goto(link);
  const confirm = page.getByRole('button', { name: 'Confirm email' });
  await confirm.click();
  const alert = page.locator('main').getByRole('alert');
  await expect(alert).toContainText('invalid or has expired');
  await page.goto('/confirm-notifications#token=truncated');
  await expect(alert).toContainText('incomplete');
  await expect(page).toHaveURL(new URL(link).origin + '/confirm-notifications');
  await expect(confirm).toHaveCount(0);
  expect(await status(page)).toBe('off');
});

test('notifications keep the empty feed and unapproved callback form out of the workspace', async ({
  page,
}) => {
  const email = await signup(page);
  const main = page.locator('main');
  await expect(main.getByRole('heading', { name: 'Email' })).toBeVisible();
  await expect(main.getByText(email, { exact: true })).toBeVisible();
  await expect(main.getByRole('link', { name: /Manage webhooks/ })).toHaveAttribute(
    'href',
    '/dashboard/integrations',
  );
  await expect(main.getByRole('button', { name: /refresh|webhook/i })).toHaveCount(0);
  await expect(main.getByRole('textbox')).toHaveCount(0);
  await expect(main).not.toContainText('No delivery events');
  for (const width of [1280, 390, 320]) {
    await page.setViewportSize({ width, height: 840 });
    await expect(main.getByRole('button', { name: 'Enable email' })).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    if (process.env.ALKEN_OVERVIEW_SHOTS) {
      await page.screenshot({
        path: process.env.ALKEN_OVERVIEW_SHOTS + '/alerts-' + width + '.png',
      });
    }
  }
});

test('a callback approval request does not subscribe the organization', async ({ page }) => {
  await signup(page);
  await page.getByRole('link', { name: /Manage webhooks/ }).click();
  await page.getByRole('button', { name: 'Request endpoint approval' }).click();
  await page.getByLabel(/HTTPS endpoint without/).fill('https://example.invalid/hook');
  await page.getByRole('button', { name: 'Submit for review' }).click();
  await expect(page.getByText(/Awaiting operator review/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add webhook' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Withdraw request' }).click();
  await expect(page.getByRole('button', { name: 'Request endpoint approval' })).toBeVisible();
});
