import { expect, test } from '@playwright/test';

test('removes the invitation secret from the browser URL and storage', async ({ page }) => {
  const secret = 'playwright-only-invitation-secret';
  await page.goto(`/kutsu#t=${secret}`);
  await expect(page.getByRole('heading', { name: 'Tervetuloa Sujuvastiin' })).toBeVisible();
  await expect.poll(() => new URL(page.url()).pathname).toBe('/kutsu');

  const browserState = await page.evaluate(() => ({
    url: window.location.href,
    historyState: JSON.stringify(window.history.state),
    localStorageLength: window.localStorage.length,
    sessionStorageLength: window.sessionStorage.length,
  }));
  expect(browserState.url).not.toContain(secret);
  expect(browserState.historyState).not.toContain(secret);
  expect(browserState.localStorageLength + browserState.sessionStorageLength).toBe(0);
});
