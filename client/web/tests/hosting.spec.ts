import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test.skip(
  process.env.ALKEN_TEST_HOSTING !== '1' || process.env.ALKEN_TEST_CUSTOMER !== '1',
  'Requires the local Firebase export and isolated customer API',
);

const api = 'http://localhost:3345/customer';

test('homepage and dashboard revalidate their HTML on each visit', async ({ request }) => {
  for (const path of ['/', '/dashboard', '/dashboard/assets', '/dashboard/schedules']) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
    expect(response.headers()['cache-control'], path).toContain('no-cache');
  }
});

test('account forms load the current password policy on each visit', async ({ request }) => {
  for (const path of [
    '/recover',
    '/recover?action=reset',
    '/signup',
    '/login',
    '/join',
    '/confirm-notifications',
  ]) {
    const response = await request.get(path);
    expect(response.status(), path).toBe(200);
    expect(response.headers()['cache-control'], path).toContain('no-store');
  }
});

test('old public links open the shared network and homepage sections', async ({ page }) => {
  await page.goto('/solutions');
  await expect(page).toHaveURL(/\/#solutions$/);
  await expect(page.locator('#solutions-heading')).toBeInViewport();
  await page.goto('/network/index.html');
  await expect(page).toHaveURL(/\/network$/);
  await expect(page.getByRole('heading', { level: 1, name: 'Network' })).toBeVisible();
  await expect(page.getByRole('banner')).toHaveCSS('background-color', 'rgb(9, 9, 9)');
  await page.goto('/leaderboard');
  await expect(page).toHaveURL(/\/network#leaderboard$/);
  await expect(page.locator('#leaderboard')).toHaveAttribute('aria-current', 'page');
});

test('when the browser drops the session, the user gets a clear recovery step', async ({
  page,
}) => {
  await page.route(api + '/auth/session', async (route) => {
    await page.context().clearCookies();
    await route.continue();
  });
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Storage tests');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.locator('main').getByRole('alert')).toContainText('Allow cookies');
  await expect(page).toHaveURL(/\/signup$/);
});

test('only the configured frontend can make credentialed requests', async ({
  request,
  baseURL,
}) => {
  const headers = {
    Origin: baseURL!,
    'Access-Control-Request-Method': 'POST',
    'Access-Control-Request-Headers': 'content-type,x-alken-client,x-alken-workspace',
  };
  const preflight = await request.fetch(api + '/auth/login', { method: 'OPTIONS', headers });
  expect(preflight.status()).toBe(204);
  expect(preflight.headers()['access-control-allow-origin']).toBe(baseURL);
  expect(preflight.headers()['access-control-allow-credentials']).toBe('true');
  const session = await request.get(api + '/auth/session', { headers: { Origin: baseURL! } });
  expect(session.status()).toBe(401);
  expect(session.headers()['access-control-allow-origin']).toBe(baseURL);
  for (const method of ['OPTIONS', 'GET', 'POST']) {
    const denied = await request.fetch(api + '/auth/session', {
      method,
      headers: { ...headers, Origin: 'https://untrusted.invalid', 'X-Alken-Client': 'web' },
    });
    expect(denied.status()).toBe(403);
    expect(denied.headers()['access-control-allow-origin']).toBeUndefined();
  }
  expect(
    (await request.post(api + '/auth/logout', { headers: { Origin: baseURL! } })).status(),
  ).toBe(403);
});

test('customer stays on Firebase through signup, a private schedule, logout and return', async ({
  page,
  baseURL,
}) => {
  const email = randomUUID() + '@example.invalid';
  const password = randomUUID();
  const visited = new Set<string>();
  page.on('framenavigated', (frame) => {
    if (frame === page.mainFrame()) visited.add(new URL(frame.url()).origin);
  });
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Storage tests');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await Promise.all([
    page.waitForResponse(api + '/auth/signup').then(async (response) => {
      expect(response.status()).toBe(201);
      expect((await response.json()).token).toBeUndefined();
    }),
    page.getByRole('button', { name: 'Create account' }).click(),
  ]);
  await expect(page.getByRole('heading', { name: 'Portfolio' })).toBeVisible();
  const cookie = (await page.context().cookies()).find((c) => c.name === '__Host-alken-session');
  expect(
    Boolean(cookie?.httpOnly && cookie.secure && cookie.sameSite === 'None' && cookie.partitionKey),
  ).toBe(true);
  await page.getByRole('link', { name: 'Register asset' }).click();
  await page.getByLabel('Asset name').fill('Depot battery');
  await page.getByLabel('Battery power').fill('20');
  await page.getByLabel('Energy capacity').fill('40');
  await page.getByLabel('Round-trip efficiency').fill('86');
  await page.getByLabel('Wear cost').fill('4');
  const saved = page.waitForRequest(
    (req) => req.method() === 'POST' && req.url() === api + '/assets',
  );
  await page.getByRole('button', { name: 'Register asset' }).click();
  expect(Boolean((await saved).headers()['x-alken-workspace'])).toBe(true);
  await expect(page.getByRole('heading', { name: 'Depot battery' })).toBeVisible();
  await page.reload();
  await page.getByRole('link', { name: 'Request schedule' }).click();
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Planner selection').selectOption('baseline');
  await page.getByLabel('Starting battery energy').fill('20');
  await page.getByRole('button', { name: 'Review schedule' }).click();
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/[a-f0-9]{32}$/);
  const job = page.url();
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Depot battery' })).toBeVisible();
  await page.getByRole('button', { name: 'Log out' }).click();
  await page.waitForURL('**/login');
  expect((await page.context().cookies()).some((c) => c.name === '__Host-alken-session')).toBe(
    false,
  );
  await page.goto(job);
  await page.waitForURL('**/login?next=*');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button', { name: 'Log in' }).click();
  await expect(page).toHaveURL(job);
  await expect(page.getByRole('heading', { name: 'Depot battery' })).toBeVisible();
  expect([...visited]).toEqual([baseURL]);
});
