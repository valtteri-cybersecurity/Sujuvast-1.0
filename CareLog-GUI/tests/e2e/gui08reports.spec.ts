import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-08: the report view. The preview data is the shared synthetic visit store, the same as Käynnit.
// The order of the parts in a native date field follows the language of the browser process, not the
// locale of the page. Without this an English machine reads typed digits as month, day, year.
test.use({
  locale: 'fi-FI',
  timezoneId: 'Europe/Helsinki',
  launchOptions: { args: ['--lang=fi-FI'], env: { ...process.env, LANGUAGE: 'fi_FI' } },
});

const NOW = new Date('2026-12-08T10:30:00Z');
const desktop = { width: 1440, height: 900 };
const phone = { width: 390, height: 844 };

function watchProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error' || message.type() === 'warning') {
      problems.push(`console ${message.type()}: ${message.text()}`);
    }
  });
  // The view makes no request outside the development server.
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.hostname !== '127.0.0.1' && url.hostname !== 'localhost') {
      problems.push(`external request: ${url.origin}`);
    }
  });
  return problems;
}

async function openReports(page: Page, address = '/raportit') {
  await page.clock.setFixedTime(NOW);
  await page.goto(address);
  await expect(page.getByRole('heading', { level: 1, name: 'Raportit' })).toBeAttached();
}

function tile(page: Page, label: string): Locator {
  // The exact label: Kulut must not find Palvelutulo − kulut.
  return page.locator('.reports-tile').filter({ has: page.locator('.calendar-summary__label').getByText(label, { exact: true }) });
}

async function tileValue(page: Page, label: string): Promise<string> {
  const text = await tile(page, label).locator('.calendar-summary__value').innerText();
  return text.replace(/\s/gu, ' ');
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

/**
 * How far any shown part of the report reaches past the right edge of the screen. The workspace
 * clips its overflow, so the page width alone would not reveal a cut-off chart.
 */
async function clippedContent(page: Page): Promise<number> {
  return page.evaluate(() => {
    const width = document.documentElement.clientWidth;
    let worst = 0;
    for (const element of document.querySelectorAll('.reports-page *')) {
      const box = element.getBoundingClientRect();
      if (box.width > 0 && box.height > 0) {
        worst = Math.max(worst, box.right - width);
      }
    }
    return worst;
  });
}

test('the month report agrees with the month summary of Käynnit, and the year with its months', async ({ page }) => {
  const problems = watchProblems(page);
  await page.setViewportSize(desktop);
  await openReports(page);
  await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeVisible();
  await expect(page.getByText('Esikatselu: luvut ovat synteettistä esimerkkidataa.')).toBeVisible();
  const visits = await tileValue(page, 'Toteutuneet käynnit');
  const hours = await tileValue(page, 'Toteutunut työaika');
  const kilometres = await tileValue(page, 'Kilometrit');
  const difference = await tileValue(page, 'Palvelutulo − kulut');

  await page.goto('/kaynnit?nakyma=kuukausi');
  const month = page.getByRole('region', { name: 'Kuukauden yhteenveto' });
  async function figure(label: string): Promise<string> {
    const value = month.locator('.calendar-summary__tile').filter({ hasText: label }).locator('.calendar-summary__value');
    return (await value.innerText()).replace(/\s/gu, ' ');
  }
  await expect(month).toBeVisible();
  expect(await figure('Käynnit')).toBe(visits);
  expect(await figure('Työaika')).toBe(hours);
  expect(await figure('Kilometrit')).toBe(kilometres);
  // Käynnit writes euros without a thousands space; the sums of the month are below a thousand.
  expect(await figure('Tulos')).toBe(difference);

  await openReports(page, '/raportit?jakso=vuosi');
  const months = page.getByRole('list', { name: 'Käynnit kuukausittain 2026' });
  await expect(months.getByRole('listitem')).toHaveCount(12);
  let sum = 0;
  for (const value of await months.locator('.reports-bars__value').allInnerTexts()) {
    sum += Number(value);
  }
  expect(String(sum)).toBe(await tileValue(page, 'Toteutuneet käynnit'));
  expect(problems).toEqual([]);
});

test('a free range, a client, a service and the Excel export behave as the backend allows', async ({ page }) => {
  const problems = watchProblems(page);
  await page.setViewportSize(desktop);
  await openReports(page, '/raportit?jakso=vali&alku=2026-06-01&loppu=2026-07-31');
  await expect(page.getByText('1.6.2026 – 31.7.2026')).toBeVisible();
  // Seven completed visits in June and visit 219, which started on 1 July in Helsinki.
  await expect(tile(page, 'Toteutuneet käynnit').locator('.calendar-summary__value')).toHaveText('8');

  await page.getByLabel('Alkaen').fill('2026-08-01');
  await expect(page.getByRole('alert')).toHaveText('Alkupäivä ei voi olla loppupäivän jälkeen.');
  await page.getByLabel('Alkaen').fill('2026-06-01');
  await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeVisible();

  const client = page.getByRole('combobox', { name: 'Asiakas' });
  await client.click();
  await client.fill('Hilma');
  await page.getByRole('listbox', { name: 'Asiakas' }).getByRole('option', { name: 'Hilma Esimerkki' }).click();
  await expect(page).toHaveURL(/asiakas=6/);
  await expect(tile(page, 'Kulut').locator('.calendar-summary__value')).toHaveText('Ei eritelty');
  await expect(tile(page, 'Palvelutulo − kulut').locator('.calendar-summary__value')).toHaveText('Ei laskettavissa');

  const service = page.getByRole('combobox', { name: 'Palvelu' });
  await service.click();
  await page.getByRole('listbox', { name: 'Palvelu' }).getByRole('option').nth(1).click();
  await expect(
    page.getByText('Raporttia ei voi vielä rajata yhtä aikaa asiakkaan ja palvelun mukaan. Poista toinen rajaus.'),
  ).toBeVisible();
  await expect(page.locator('.reports-tile')).toHaveCount(0);
  await page.getByRole('button', { name: 'Poista rajaukset' }).click();
  await expect(tile(page, 'Kulut').locator('.calendar-summary__value')).not.toHaveText('Ei eritelty');

  const exportButton = page.getByRole('button', { name: 'Vie Exceliin' });
  await expect(exportButton).toHaveAttribute('aria-disabled', 'true');
  const downloads: string[] = [];
  page.on('download', (download) => downloads.push(download.suggestedFilename()));
  // The button stays in the Tab order while no export exists, so it can tell why it does nothing.
  await exportButton.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Excel-vienti ei ole vielä käytettävissä. Tiedostoa ei muodostettu.')).toBeVisible();
  expect(downloads).toEqual([]);
  expect(problems).toEqual([]);
});

test('a range date typed with the keyboard stays in the field and makes no history entries', async ({ page }) => {
  const problems = watchProblems(page);
  await page.setViewportSize(desktop);
  await openReports(page, '/raportit?jakso=vali&alku=2026-06-01&loppu=2026-07-31');
  await expect(page.getByText('1.6.2026 – 31.7.2026')).toBeVisible();
  const before = await page.evaluate(() => window.history.length);
  const from = page.getByLabel('Alkaen');
  await from.focus();
  await page.keyboard.type('15052026');
  await expect(from).toHaveValue('2026-05-15');
  await expect(page.getByText('15.5.2026 – 31.7.2026')).toBeVisible();
  await expect(page).toHaveURL(/alku=2026-05-15/);
  await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeVisible();
  expect(await page.evaluate(() => window.history.length)).toBe(before);
  expect(problems).toEqual([]);
});

test('the period choice and the bars work with the keyboard and show their focus', async ({ page }) => {
  const problems = watchProblems(page);
  await page.setViewportSize(desktop);
  await openReports(page);
  await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeVisible();
  const year = page.getByRole('group', { name: 'Raportin jakso' }).getByRole('button', { name: 'Vuosi' });
  await year.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  await expect(year).toBeFocused();
  expect(await year.evaluate((element) => window.getComputedStyle(element).outlineStyle)).toBe('solid');
  await page.keyboard.press('Enter');
  await expect(year).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('button', { name: /Vuosi 2026/ })).toBeVisible();

  // Tab leaves a filter for the next one; the open list of names is not a Tab stop of its own.
  await page.getByRole('combobox', { name: 'Asiakas' }).focus();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('combobox', { name: 'Palvelu' })).toBeFocused();

  const kilometres = page.getByRole('group', { name: 'Kuvaajan luku' }).getByRole('button', { name: 'Kilometrit' });
  await kilometres.focus();
  await page.keyboard.press('Space');
  await expect(page.getByRole('list', { name: 'Kilometrit kuukausittain 2026' })).toBeVisible();
  await page.getByRole('button', { name: 'Edellinen vuosi' }).press('Enter');
  await expect(page.getByRole('button', { name: /Vuosi 2025/ })).toBeVisible();
  await expect(page).toHaveURL(/jakso=vuosi&pvm=2025-01-01/);
  await page.goBack();
  await expect(page.getByRole('button', { name: /Vuosi 2026/ })).toBeVisible();
  expect(problems).toEqual([]);
});

test('every width shows the whole report without overflow, and the phone bar marks Raportit', async ({ page }) => {
  test.setTimeout(120000);
  const problems = watchProblems(page);
  const sizes = [
    { width: 320, height: 640 },
    { width: 375, height: 667 },
    { width: 390, height: 844 },
    { width: 768, height: 1024 },
    { width: 1024, height: 768 },
    { width: 1366, height: 768 },
    { width: 1920, height: 1080 },
  ];
  for (const size of sizes) {
    await page.setViewportSize(size);
    const addresses = [
      '/raportit',
      '/raportit?jakso=viikko&pvm=2026-12-28',
      '/raportit?jakso=vuosi',
      '/raportit?jakso=vali&alku=2026-01-01&loppu=2026-12-31&asiakas=5',
    ];
    for (const address of addresses) {
      await openReports(page, address);
      await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' }), `${size.width} ${address}`).toBeVisible();
      expect(await horizontalOverflow(page), `${size.width} ${address}`).toBeLessThanOrEqual(0);
      expect(await clippedContent(page), `${size.width} ${address} clipped`).toBeLessThanOrEqual(0);
      const kinds = page.getByRole('group', { name: 'Raportin jakso' });
      for (const name of ['Viikko', 'Kuukausi', 'Vuosi', 'Aikaväli']) {
        const box = await kinds.getByRole('button', { name }).boundingBox();
        expect(box, `${size.width} ${name}`).not.toBeNull();
        expect(box!.height, `${size.width} ${name}`).toBeGreaterThanOrEqual(48);
        expect(box!.x + box!.width, `${size.width} ${name}`).toBeLessThanOrEqual(size.width);
      }
    }
    if (size.width < 1024) {
      const bar = page.getByRole('navigation', { name: 'Alanavigaatio' });
      await expect(bar.getByRole('button', { name: 'Raportit' })).toHaveAttribute('aria-current', 'page');
    }
  }
  expect(problems).toEqual([]);
});

test('capture GUI-08 report screenshots', async ({ page }) => {
  test.setTimeout(180000);
  const problems = watchProblems(page);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui08reports');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const views = [
    { name: 'month', address: '/raportit' },
    { name: 'week', address: '/raportit?jakso=viikko' },
    { name: 'year', address: '/raportit?jakso=vuosi' },
    { name: 'range-client', address: '/raportit?jakso=vali&alku=2026-06-01&loppu=2026-07-31&asiakas=6' },
  ];
  for (const size of [desktop, { width: 1920, height: 1080 }, phone]) {
    await page.setViewportSize(size);
    for (const view of views) {
      await openReports(page, view.address);
      await expect(page.getByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeVisible();
      await page.evaluate(async () => {
        await document.fonts.ready;
      });
      await page.screenshot({
        path: path.join(directory, `reports-${view.name}-${size.width}x${size.height}.png`),
        animations: 'disabled',
        fullPage: true,
      });
    }
  }
  expect(problems).toEqual([]);
});
