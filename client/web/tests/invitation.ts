import { expect, type Page } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';

export async function invitationLink(page: Page, email: string) {
  await page.goto('/dashboard/settings#team');
  await page.getByLabel('Invite by email').fill(email);
  await page.getByRole('button', { name: 'Send invitation' }).click();
  await expect(page.getByRole('button', { name: 'Cancel invitation' })).toBeVisible();
  const mailbox = process.env.ALKEN_TEST_MAILBOX!;
  let link = '';
  await expect
    .poll(
      () => {
        if (!existsSync(mailbox)) return false;
        for (const line of readFileSync(mailbox, 'utf8').split('\n').slice(0, -1)) {
          const message = JSON.parse(line);
          if (message.to === email && new URL(message.url).pathname === '/join') link = message.url;
        }
        return !!link;
      },
      { timeout: 10000 },
    )
    .toBe(true);
  const url = new URL(link);
  expect(url.origin).toBe(new URL(page.url()).origin);
  expect(await page.content()).not.toContain(url.hash.slice(7));
  return link;
}
