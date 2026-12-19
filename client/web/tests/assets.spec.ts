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
  await expect(page.getByRole('main').getByRole('alert')).toContainText('24 MWh');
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
  await expect(page.getByRole('main').getByRole('alert')).toContainText(
    'cannot exceed plant capacity',
  );
  await expect(grid).toBeFocused();
  await grid.fill('3');
  await register.click();
  await expect(page.getByRole('heading', { name: 'Wind farm', exact: true })).toBeVisible();
  await page.getByRole('link', { name: 'Edit asset' }).click();
  await expect(page.getByLabel('Allow charging from the grid')).toBeChecked();
  await expect(page.getByLabel('Power source')).toHaveValue('wind');
  await expect(page.getByLabel('Battery power')).toHaveValue('2');
});
