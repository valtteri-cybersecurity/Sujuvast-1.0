import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-R01: the shared app shell, sidebar, top bar, page container, page header and action bar.

test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

const NOW = new Date('2026-12-08T10:30:00Z');

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  const result = await locator.boundingBox();
  if (!result) {
    throw new Error('Element is not rendered.');
  }
  return result;
}

async function openMode(page: Page, mode: string) {
  await page.clock.setFixedTime(NOW);
  await page.goto('/luo-kaynti');
  await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
  await expect(page.getByRole('form', { name: mode })).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

const views = [
  { name: 'login', url: '/kirjaudu', mode: '' },
  { name: 'home', url: '/etusivu', mode: '' },
  { name: 'quick', url: '/luo-kaynti', mode: 'Pikamerkintä' },
  { name: 'detailed', url: '/luo-kaynti', mode: 'Laajanäkymä' },
  { name: 'complete', url: '/luo-kaynti', mode: 'Merkitse toteutuneeksi' },
];

const screens = [
  { width: 2560, height: 1440 },
  { width: 1920, height: 1080 },
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
  { width: 1024, height: 768 },
  { width: 768, height: 1024 },
  { width: 390, height: 844 },
  { width: 360, height: 800 },
];

test('no view scrolls sideways at the required screen sizes', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of screens) {
    await page.setViewportSize(viewport);
    for (const view of views) {
      if (view.mode) {
        await openMode(page, view.mode);
      } else {
        await page.goto(view.url);
      }
      expect(await horizontalOverflow(page), `${view.name} ${viewport.width}x${viewport.height}`).toBeLessThanOrEqual(0);
    }
  }
});

test('the sidebar, the page padding and the standard content width follow the shared sizes', async ({ page }) => {
  for (const viewport of [{ width: 1024, height: 768 }, { width: 1440, height: 900 }, { width: 1920, height: 1080 }, { width: 2560, height: 1440 }]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Pikamerkintä');
    const sidebar = await box(page.locator('.desktop-sidebar'));
    expect(sidebar.width, `${label} sidebar`).toBeGreaterThanOrEqual(240);
    expect(sidebar.width, `${label} sidebar`).toBeLessThanOrEqual(260);

    const content = await box(page.locator('.page-container'));
    const workspace = await box(page.locator('.app-workspace'));
    expect(content.width, `${label} standard width`).toBeLessThanOrEqual(1400);
    const left = content.x - workspace.x;
    const right = workspace.x + workspace.width - (content.x + content.width);
    expect(Math.abs(left - right), `${label} centred`).toBeLessThan(1);
    expect(left, `${label} padding`).toBeGreaterThanOrEqual(24);
    if (content.width < 1400) {
      expect(left, `${label} padding`).toBeLessThanOrEqual(40);
    } else {
      // A wide screen gives the standard view its whole width and centres it.
      expect(viewport.width, label).toBeGreaterThanOrEqual(1920);
    }
  }
});

test('the page container offers compact, standard and wide widths', async ({ page }) => {
  await page.setViewportSize({ width: 2560, height: 1440 });
  await page.goto('/etusivu');
  const widths = await page.evaluate(() => {
    const result: Record<string, number> = {};
    const main = document.getElementById('main-content') as HTMLElement;
    for (const width of ['compact', 'standard', 'wide']) {
      const probe = document.createElement('div');
      probe.className = `page-container page-container--${width}`;
      main.appendChild(probe);
      result[width] = probe.getBoundingClientRect().width;
      probe.remove();
    }
    return result;
  });
  expect(widths.compact).toBe(960);
  expect(widths.standard).toBe(1400);
  expect(widths.wide).toBe(1600);
});

test('settings and sign-out sit at the bottom of the sidebar and stay reachable on a low screen', async ({ page }) => {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 1920, height: 1080 }, { width: 1280, height: 600 }]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/etusivu');
    const sidebar = page.locator('.desktop-sidebar');
    const logout = sidebar.getByRole('button', { name: 'Kirjaudu ulos' });
    const settings = sidebar.getByRole('button', { name: 'Asetukset' });
    const reports = sidebar.getByRole('button', { name: 'Raportit' });

    for (const item of await sidebar.locator('.nav-item').all()) {
      const size = await box(item);
      expect(size.height, `${label} row height`).toBeGreaterThanOrEqual(48);
      expect(size.height, `${label} row height`).toBeLessThanOrEqual(52);
    }
    const fontSize = await reports.evaluate((element) => parseFloat(window.getComputedStyle(element).fontSize));
    expect(fontSize, label).toBeGreaterThanOrEqual(16);
    const icon = await box(reports.locator('svg'));
    expect(icon.width, label).toBeGreaterThanOrEqual(20);
    expect(icon.width, label).toBeLessThanOrEqual(24);

    if (viewport.height >= 700) {
      // The main links at the top, settings and sign-out at the bottom, with free room between.
      const frame = await box(sidebar);
      const logoutBox = await box(logout);
      expect(frame.y + frame.height - (logoutBox.y + logoutBox.height), `${label} at the bottom`).toBeLessThanOrEqual(32);
      expect((await box(settings)).y - ((await box(reports)).y + (await box(reports)).height), `${label} room`).toBeGreaterThan(40);
    } else {
      // A low screen scrolls the sidebar itself, so sign-out is reached without hiding anything.
      await logout.scrollIntoViewIfNeeded();
      await expect(logout).toBeInViewport({ ratio: 1 });
      await expect(sidebar.getByRole('button', { name: 'Etusivu' })).toHaveCount(1);
    }
  }
});

test('the page header shares the top row with the top bar on a wide screen and is hidden on a phone', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openMode(page, 'Pikamerkintä');
  const title = page.getByRole('heading', { level: 1, name: 'Luo käynti' });
  const titleBox = await box(title);
  const topBar = await box(page.locator('.app-topbar .utility-bar'));
  expect(titleBox.y, 'same row').toBeLessThan(topBar.y + topBar.height);
  expect(titleBox.x + titleBox.width, 'no overlap').toBeLessThan(topBar.x);
  const size = await title.evaluate((element) => parseFloat(window.getComputedStyle(element).fontSize));
  expect(size).toBeGreaterThanOrEqual(30);
  expect(size).toBeLessThanOrEqual(36);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.locator('.app-topbar')).toBeHidden();
  const hidden = await box(page.locator('.page-header'));
  expect(hidden.width).toBeLessThanOrEqual(1);
});

test('the primary action is centred with the shared width on a wide screen and full width on a phone', async ({ page }) => {
  for (const viewport of [{ width: 1024, height: 768 }, { width: 1440, height: 900 }, { width: 1920, height: 1080 }]) {
    for (const mode of ['Pikamerkintä', 'Laajanäkymä', 'Merkitse toteutuneeksi']) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      const form = page.getByRole('form', { name: mode });
      const save = await box(form.locator('.visit-form__save'));
      const bar = await box(form.locator('.action-bar'));
      expect(Math.abs(save.x + save.width / 2 - (bar.x + bar.width / 2)), `${label} centred`).toBeLessThan(1);
      expect(save.width, `${label} width`).toBeGreaterThanOrEqual(299);
      expect(save.width, `${label} width`).toBeLessThanOrEqual(360);
      expect(save.height, `${label} height`).toBeGreaterThanOrEqual(52);
      expect(save.height, `${label} height`).toBeLessThanOrEqual(60);
    }
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await openMode(page, 'Pikamerkintä');
  const form = page.getByRole('form', { name: 'Pikamerkintä' });
  const save = await box(form.locator('.visit-form__save'));
  const bar = await box(form.locator('.action-bar'));
  expect(Math.abs(save.width - bar.width)).toBeLessThan(1);
});

test('desktop form controls follow the shared sizes', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  for (const mode of ['Pikamerkintä', 'Laajanäkymä', 'Merkitse toteutuneeksi']) {
    await openMode(page, mode);
    const form = page.getByRole('form', { name: mode });
    for (const control of await form.locator('select.visit-control:visible, input.visit-control:visible').all()) {
      const size = await box(control);
      const name = await control.evaluate((element) => element.id);
      expect(size.height, `${mode} ${name}`).toBeGreaterThanOrEqual(48);
      expect(size.height, `${mode} ${name}`).toBeLessThanOrEqual(56);
    }
    for (const tab of await page.locator('.visit-modes__button').all()) {
      const size = await box(tab);
      expect(size.height, `${mode} tab`).toBeGreaterThanOrEqual(48);
      expect(size.height, `${mode} tab`).toBeLessThanOrEqual(56);
    }
    const heading = form.locator('.form-section__title').first();
    const headingSize = await heading.evaluate((element) => parseFloat(window.getComputedStyle(element).fontSize));
    expect(headingSize, mode).toBeGreaterThanOrEqual(20);
    expect(headingSize, mode).toBeLessThanOrEqual(24);
  }
});

test('the planning forms fit the screen without scrolling on the desktop', async ({ page }) => {
  const cases = [
    { mode: 'Pikamerkintä', viewport: { width: 1440, height: 900 } },
    { mode: 'Pikamerkintä', viewport: { width: 1920, height: 1080 } },
    { mode: 'Laajanäkymä', viewport: { width: 1440, height: 1024 } },
    { mode: 'Laajanäkymä', viewport: { width: 1920, height: 1080 } },
  ];
  for (const { mode, viewport } of cases) {
    const label = `${mode} ${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, mode);
    const save = await box(page.getByRole('form', { name: mode }).getByRole('button', { name: 'Tallenna käynti' }));
    const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    console.log(`${label}: save bottom ${Math.round(save.y + save.height)}, scrollable ${scrollable}`);
    expect(save.y + save.height, label).toBeLessThanOrEqual(viewport.height);
    expect(scrollable, label).toBeLessThanOrEqual(0);
  }
});

test('the detailed view shows the whole form and the save button without scrolling at 1440 x 900', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await openMode(page, 'Laajanäkymä');
  const form = page.getByRole('form', { name: 'Laajanäkymä' });
  await expect(form.getByRole('button', { name: /Lisävalinnat/ })).toHaveAttribute('aria-expanded', 'false');
  const saveButton = form.getByRole('button', { name: 'Tallenna käynti' });
  const save = await box(saveButton);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  expect(save.y + save.height).toBeLessThanOrEqual(900);
  await expect(saveButton).toBeInViewport({ ratio: 1 });
  await expect(form.getByRole('textbox', { name: 'Muistiinpanot' })).toBeInViewport({ ratio: 1 });
  // The choices of the times closed, nothing moves.
  await form.getByRole('button', { name: /Alkamisaika/ }).click();
  await expect(form.locator('#visit-times-panel')).toBeHidden();
  expect(Math.abs((await box(saveButton)).y - save.y)).toBeLessThan(1);
});

test('closing the time choices moves nothing below them on a narrow desktop', async ({ page }) => {
  for (const viewport of [{ width: 1024, height: 900 }, { width: 1100, height: 900 }, { width: 1199, height: 900 }]) {
    for (const mode of ['Pikamerkintä', 'Laajanäkymä']) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      const form = page.getByRole('form', { name: mode });
      const note = form.getByRole('textbox', { name: 'Muistiinpanot' });
      const before = (await box(note)).y;
      await form.getByRole('button', { name: /Alkamisaika/ }).click();
      await expect(form.locator('#visit-times-panel')).toBeHidden();
      const after = (await box(note)).y;
      expect(Math.abs(after - before), `${label} jump`).toBeLessThan(1);
    }
  }
});

test('the form keeps what was typed when the window narrows past the compact limit', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await openMode(page, 'Pikamerkintä');
  const form = page.getByRole('form', { name: 'Pikamerkintä' });
  await form.getByLabel('Asiakas', { exact: true }).selectOption('1');
  await form.getByRole('textbox', { name: 'Muistiinpanot' }).fill('Synteettinen muistiinpano');
  await page.setViewportSize({ width: 900, height: 900 });
  await expect(form.getByLabel('Asiakas', { exact: true })).toHaveValue('1');
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(form.getByRole('textbox', { name: 'Muistiinpanot' })).toHaveValue('Synteettinen muistiinpano');
});

test('home and login use the larger shared sizes', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await page.goto('/etusivu');
  // Luo käynti is a sidebar item now; the tiles of today carry the large figures.
  const visit = await box(page.getByLabel('Päänavigaatio').getByRole('button', { name: 'Luo käynti' }));
  expect(visit.height).toBeGreaterThanOrEqual(48);
  const tile = await box(page.locator('.today-tile').first());
  expect(tile.height).toBeGreaterThanOrEqual(110);
  const row = await box(page.locator('.upcoming-visits__item').first());
  expect(row.height).toBeGreaterThanOrEqual(62);

  await page.goto('/kirjaudu');
  const card = await box(page.locator('.login-card'));
  expect(card.width).toBeGreaterThanOrEqual(580);
  const input = await box(page.locator('.login-form .text-input-shell').first());
  expect(input.height).toBeGreaterThanOrEqual(56);
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0);
});
