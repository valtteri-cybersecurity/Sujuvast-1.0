import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

const origin = 'http://127.0.0.1:4174';
const notice = 'Esittelyversio – vain esimerkkitietoja';
const views = ['/etusivu', '/luo-kaynti', '/kaynnit', '/asiakkaat', '/palvelut', '/reitit', '/raportit'];
const sidebarLinks = [
  { label: 'Asiakkaat', path: '/asiakkaat' },
  { label: 'Palvelut', path: '/palvelut' },
  { label: 'Reitit', path: '/reitit' },
  { label: 'Raportit', path: '/raportit' },
  { label: 'Käynnit', path: '/kaynnit' },
  { label: 'Etusivu', path: '/etusivu' },
];

// Records every request that leaves the static site and every location request.
async function watchTraffic(page: Page): Promise<string[]> {
  const outside: string[] = [];
  page.on('request', (request) => {
    const url = request.url();
    if (!url.startsWith(origin) || url.startsWith(`${origin}/api`)) {
      outside.push(url);
    }
  });
  await page.addInitScript(() => {
    const record = () => {
      (window as unknown as { locationRequested: boolean }).locationRequested = true;
    };
    Object.defineProperty(navigator, 'geolocation', {
      value: { getCurrentPosition: record, watchPosition: record, clearWatch: record },
    });
  });
  return outside;
}

async function expectNoStoredData(page: Page) {
  const stored = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    location: Boolean((window as unknown as { locationRequested?: boolean }).locationRequested),
  }));
  expect(stored).toEqual({ local: 0, session: 0, location: false });
}

async function expectNoHorizontalOverflow(page: Page) {
  const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(hasOverflow).toBe(false);
}

test('the login page offers only the demo entry', async ({ page }) => {
  const outside = await watchTraffic(page);
  await page.goto('/kirjaudu');

  await expect(page.getByText(notice)).toBeVisible();
  await expect(page.getByLabel('Sähköposti tai käyttäjätunnus')).toHaveCount(0);
  await expect(page.getByLabel('Salasana', { exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: 'Tutustu esittelyversioon' }).click();
  await expect(page).toHaveURL(`${origin}/etusivu`);
  await expect(page.getByRole('heading', { name: 'Tervetuloa' })).toBeVisible();
  await expectNoStoredData(page);
  expect(outside).toEqual([]);
});

test('every view opens directly and survives a reload', async ({ page }) => {
  const outside = await watchTraffic(page);
  for (const view of views) {
    await page.goto(view);
    await expect(page).toHaveURL(`${origin}${view}`);
    await expect(page.getByText(notice)).toBeVisible();
    await page.reload();
    await expect(page).toHaveURL(`${origin}${view}`);
    await expect(page.getByText(notice)).toBeVisible();
    await expect(page.locator('main')).not.toBeEmpty();
  }
  await expectNoStoredData(page);
  expect(outside).toEqual([]);
});

test('the sidebar navigates between the views and logs out', async ({ page }) => {
  const outside = await watchTraffic(page);
  await page.goto('/etusivu');
  const sidebar = page.getByRole('navigation').first();
  for (const link of sidebarLinks) {
    await sidebar.getByRole('button', { name: link.label, exact: true }).click();
    await expect(page).toHaveURL(`${origin}${link.path}`);
  }

  await page.getByRole('button', { name: 'Luo käynti' }).first().click();
  await expect(page).toHaveURL(`${origin}/luo-kaynti`);

  await page.getByRole('button', { name: 'Kirjaudu ulos' }).first().click();
  await expect(page).toHaveURL(`${origin}/kirjaudu`);
  await expect(page.getByRole('button', { name: 'Tutustu esittelyversioon' })).toBeVisible();
  await expectNoStoredData(page);
  expect(outside).toEqual([]);
});

test('the views fit narrow and wide screens', async ({ page }) => {
  const outside = await watchTraffic(page);
  const viewports = [
    { width: 360, height: 844 },
    { width: 768, height: 1024 },
    { width: 1920, height: 1080 },
  ];
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const view of ['/kirjaudu', ...views]) {
      await page.goto(view);
      await expect(page.getByText(notice)).toBeVisible();
      await expectNoHorizontalOverflow(page);
    }
  }
  expect(outside).toEqual([]);
});
