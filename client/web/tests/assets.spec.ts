import { randomUUID } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';

test.skip(process.env.ALKEN_TEST_CUSTOMER !== '1', 'Requires the isolated customer API');

test.beforeEach(async ({ page }) => {
  await page.goto('/signup');
  await page.getByLabel('Organization').fill('Equipment tests');
  await page.getByLabel('Email').fill(randomUUID() + '@example.invalid');
  await page.getByLabel('Password').fill(randomUUID());
  await page.getByRole('button', { name: 'Create account' }).click();
  await page.waitForURL('**/dashboard');
  await page.goto('/dashboard/assets/new');
});

async function battery(page: Page) {
  await page.getByLabel('Battery power').fill('2');
  await page.getByLabel('Energy capacity').fill('4');
  await page.getByLabel('Round-trip efficiency').fill('87.3');
  await page.getByLabel('Wear cost').fill('6.723');
}

test('add asset keeps the originating screen, restores focus and supports deep links', async ({
  page,
}) => {
  const dialog = page.getByRole('dialog', { name: 'Add asset' });
  const name = dialog.getByLabel('Asset name');
  await expect(name).toBeFocused();
  await expect(dialog).toHaveJSProperty('open', true);
  await expect(dialog).toHaveCSS('background-color', 'rgb(255, 255, 255)');
  await expect(name).toHaveCSS('color-scheme', 'light');
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/\/dashboard\/assets$/);
  const add = page.getByRole('link', { name: 'Add asset' });
  await add.focus();
  await page.keyboard.press('Enter');
  await expect(name).toBeFocused();
  await expect(page).toHaveURL(/\/dashboard\/assets\/new$/);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(add).toBeFocused();
  await page.goto('/dashboard');
  await page.getByRole('link', { name: 'Register asset' }).click();
  await expect(dialog).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(dialog).toHaveCount(0);
  await page.goForward();
  await expect(dialog).toBeVisible();
  await page.reload();
  await expect(name).toBeFocused();
  await dialog.getByRole('button', { name: 'Close' }).click();
  await expect(page).toHaveURL(/\/dashboard\/assets$/);
});

test('the portfolio opens the right equipment and market without losing the overview', async ({
  page,
}) => {
  await page.goto('/dashboard');
  const dialog = page.getByRole('dialog', { name: 'Add asset' });
  for (const [label, kind] of [
    ['Flexible load', 'consumer'],
    ['Renewable plant with battery', 'producer'],
    ['Battery', 'storage'],
  ]) {
    const link = page.getByRole('link', { name: label, exact: true });
    await link.click();
    await expect(dialog.getByLabel('Equipment')).toHaveValue(kind);
    if (kind === 'producer') await expect(dialog.getByLabel('Market')).toHaveValue('caiso');
    await page.keyboard.press('Escape');
    await expect(link).toBeFocused();
  }
});

test('the editor fits short screens and keeps the controls reachable', async ({ page }) => {
  const dialog = page.getByRole('dialog');
  const name = dialog.getByLabel('Asset name');
  await dialog.getByLabel('Market').selectOption('caiso');
  await dialog.getByLabel('Equipment').selectOption('producer');
  for (const width of [1440, 1024, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 600 });
    await expect(dialog).toBeInViewport({ ratio: 1 });
    await expect(dialog.getByRole('button', { name: 'Register asset' })).toBeInViewport();
    expect(await dialog.evaluate((d) => d.scrollWidth <= d.clientWidth)).toBe(true);
    expect(await name.evaluate((input) => input.clientWidth)).toBeLessThan(400);
    await dialog.getByLabel('Wear cost').focus();
    await expect(dialog.getByLabel('Wear cost')).toBeInViewport();
    await name.focus();
    await expect(name).toBeInViewport();
  }
});

test('registering from a request returns to scheduling with the new asset selected', async ({
  page,
}) => {
  await page.goto('/dashboard/schedules/new');
  const add = page.getByRole('link', { name: 'Add asset' });
  await add.click();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/new$/);
  await add.click();
  await page.getByLabel('Asset name').fill('West battery');
  await battery(page);
  await page.getByRole('button', { name: 'Register asset' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/new\?asset=.+/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: 'Asset', exact: true })).toContainText(
    'West battery',
  );
});

test('edit a battery in place and stop or resume scheduling on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 810 });
  await page.getByLabel('Asset name').fill('Ontario battery');
  await page.getByRole('combobox', { name: 'Market', exact: true }).selectOption('ieso');
  await battery(page);
  await page.getByRole('button', { name: 'Register asset' }).click();
  await expect(page.getByRole('heading', { name: 'Ontario battery', exact: true })).toBeVisible();
  const address = page.url();
  await expect(page.getByText('87.3%', { exact: true })).toBeVisible();
  await expect(page.getByText(/CAD\s*6\.723\/MWh/)).toBeVisible();
  await page.getByRole('link', { name: 'Edit asset' }).click();
  await expect(page.getByRole('dialog', { name: 'Edit asset' })).toBeVisible();
  await expect(page.getByLabel('Round-trip efficiency')).toHaveValue('87.3');
  await page.getByLabel('Asset name').fill('East battery');
  await page.getByLabel('Energy capacity').fill('8');
  await page.getByRole('button', { name: 'Save changes' }).click();
  await expect(page.getByRole('heading', { name: 'East battery', exact: true })).toBeVisible();
  await expect(page).toHaveURL(address);
  await expect(page.getByText('8 MWh', { exact: true })).toBeVisible();
  const stop = page.getByRole('button', { name: 'Stop scheduling' });
  const schedule = page.getByRole('link', { name: 'Request schedule' });
  await stop.click();
  await page.getByRole('button', { name: 'Keep scheduling' }).click();
  await expect(schedule).toBeVisible();
  await stop.click();
  await page.getByRole('button', { name: 'Confirm stop' }).click();
  const resume = page.getByRole('button', { name: 'Resume scheduling' });
  await expect(resume).toBeVisible();
  await expect(schedule).toHaveCount(0);
  await resume.click();
  await expect(schedule).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.goto(address + '/edit');
  await expect(page.getByRole('dialog', { name: 'Edit asset' })).toBeVisible();
  await expect(page.getByLabel('Asset name')).toHaveValue('East battery');
  await page.keyboard.press('Escape');
  await expect(page).toHaveURL(address);
  await page.getByRole('link', { name: 'Back to assets' }).click();
  const row = page.getByRole('link', { name: /East battery/ });
  await expect(row).toContainText('2 MW');
  await expect(row).toContainText('Active');
});

test('request a fixed daily energy target and reopen the saved data center request', async ({
  page,
}) => {
  await page.getByLabel('Asset name').fill('Data center');
  await page.getByLabel('Equipment').selectOption('consumer');
  await page.getByLabel('Minimum load').fill('1');
  await page.getByLabel('Maximum load').fill('2');
  await page.getByLabel('Minimum daily energy').fill('30');
  await page.getByLabel('Maximum change').fill('1');
  await page.getByRole('button', { name: 'Register asset' }).click();
  await page.getByRole('link', { name: 'Request schedule' }).click();
  const target = page.getByLabel('Daily energy target');
  await expect(target).toBeEmpty();
  await page.getByLabel('Starting load').fill('2');
  await target.fill('36');
  await page.getByText(/^Planning options/).click();
  await page.getByLabel('Planner selection').selectOption('baseline');
  await page.getByRole('button', { name: 'Review schedule' }).click();
  await expect(page.getByRole('dialog')).toContainText('36 MWh');
  await page.getByRole('button', { name: 'Request private schedule' }).click();
  await expect(page).toHaveURL(/\/dashboard\/schedules\/[0-9a-f]{32}$/);
  await page.goto('/dashboard/schedules/new');
  await expect(target).toHaveValue('36');
});

test('show the feasible daily energy and keep other load inputs intact', async ({ page }) => {
  await page.getByLabel('Asset name').fill('Factory line');
  await page.getByLabel('Equipment').selectOption('consumer');
  await page.getByLabel('Load type').selectOption('factory');
  await page.getByLabel('Minimum load').fill('0');
  await page.getByLabel('Maximum load').fill('1');
  const energy = page.getByLabel('Minimum daily energy');
  await energy.fill('26');
  await page.getByLabel('Maximum change').fill('1');
  const register = page.getByRole('button', { name: 'Register asset' });
  await register.click();
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText('24 MWh');
  await expect(energy).toBeFocused();
  await energy.fill('12');
  await register.click();
  await expect(page.getByRole('heading', { name: 'Factory line', exact: true })).toBeVisible();
  await expect(page.getByText('12 MWh', { exact: true })).toBeVisible();
  await expect(page.getByText('Factory', { exact: true })).toBeVisible();
});

test('enforce the plant connection limit and retain battery details when editing', async ({
  page,
}) => {
  await page.getByLabel('Asset name').fill('Wind farm');
  await page.getByRole('combobox', { name: 'Market', exact: true }).selectOption('caiso');
  await page.getByLabel('Equipment').selectOption('producer');
  await page.getByLabel('Power source').selectOption('wind');
  await page.getByLabel('Plant capacity').fill('3');
  const grid = page.getByLabel('Grid connection');
  await grid.fill('4');
  await page.getByLabel('Allow charging from the grid').check();
  await battery(page);
  const register = page.getByRole('button', { name: 'Register asset' });
  await register.click();
  await expect(page.getByRole('dialog').getByRole('alert')).toContainText(
    'cannot exceed plant capacity',
  );
  await expect(grid).toBeFocused();
  await grid.fill('3');
  await register.click();
  await expect(page.getByRole('heading', { name: 'Wind farm', exact: true })).toBeVisible();
  await expect(page.getByText('3 MW', { exact: true })).toHaveCount(2);
  await page.getByRole('link', { name: 'Edit asset' }).click();
  await expect(page.getByLabel('Allow charging from the grid')).toBeChecked();
  await expect(page.getByLabel('Power source')).toHaveValue('wind');
  await expect(page.getByLabel('Battery power')).toHaveValue('2');
});
