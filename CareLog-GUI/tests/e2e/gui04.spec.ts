import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

// 12:30 on Tuesday 8 December 2026 in Helsinki. The preview visits are placed relative to it.
const NOW = new Date('2026-12-08T10:30:00Z');
const desktop = { width: 1440, height: 1024 };

function watchErrors(page: Page): string[] {
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') {
      problems.push(`console: ${message.text()}`);
    }
  });
  return problems;
}

test('all three modes render without page or console errors', async ({ page }) => {
  const problems = watchErrors(page);
  for (const viewport of [desktop, { width: 390, height: 844 }, { width: 320, height: 568 }]) {
    await page.setViewportSize(viewport);
    await page.clock.setFixedTime(NOW);
    await page.goto('/luo-kaynti');
    await expect(page.getByRole('form', { name: 'Pikamerkintä' })).toBeVisible();
    for (const mode of ['Laajanäkymä', 'Merkitse toteutuneeksi', 'Pikamerkintä']) {
      await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
      await expect(page.getByRole('form', { name: mode })).toBeVisible();
    }
    await page.locator('.visit-modes').getByRole('button', { name: 'Laajanäkymä' }).click();
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await expect(page.getByRole('form', { name: 'Laajanäkymä' })).toBeVisible();
    await page.locator('.visit-modes').getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
    await page.getByLabel('Täytä manuaalisesti').check();
    await expect(page.getByRole('form', { name: 'Merkitse toteutuneeksi' })).toBeVisible();
  }
  expect(problems).toEqual([]);
});

const mobileViewports = [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
  { width: 412, height: 915 },
  { width: 430, height: 932 },
];

function isMobile(viewport: { width: number }) {
  return viewport.width < 1024;
}

function completionForm(page: Page) {
  return page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
}

function completeButton(page: Page) {
  return completionForm(page).getByRole('button', { name: 'Merkitse toteutuneeksi', exact: true });
}

async function openMode(page: Page, mode: 'Laajanäkymä' | 'Merkitse toteutuneeksi') {
  await page.clock.setFixedTime(NOW);
  await page.goto('/luo-kaynti');
  await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
  await expect(page.getByRole('form', { name: mode })).toBeVisible();
  if (mode === 'Merkitse toteutuneeksi') {
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
  }
}

async function chooseVisit(page: Page, viewport: { width: number }, title: string) {
  if (isMobile(viewport)) {
    await page.locator('#complete-visit-toggle').click();
  }
  await page.locator('.visit-pick', { hasText: title }).click();
}

async function measured(page: Page, label: string) {
  const save = await completeButton(page).boundingBox();
  const trip = await page.locator('.visit-trip__row .visit-check').boundingBox();
  if (!save || !trip) {
    throw new Error(`${label}: the save button or Kirjaa matka is not rendered.`);
  }
  const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  return { save, trip, scrollable, wide };
}

/**
 * The completion may scroll vertically (approved), never horizontally. Kirjaa matka and the
 * button keep large targets, and both are reached and shown whole.
 */
async function expectCompletionUsable(page: Page, viewport: { width: number; height: number }, label: string) {
  const result = await measured(page, label);
  console.log(`${label}: save bottom ${Math.round(result.save.y + result.save.height)}, scrollable ${result.scrollable}`);
  expect(result.wide, label).toBeLessThanOrEqual(0);
  expect(result.trip.height, `${label} Kirjaa matka height`).toBeGreaterThanOrEqual(44);
  expect(result.trip.width, `${label} Kirjaa matka width`).toBeGreaterThanOrEqual(44);
  const manual = await page.locator('.visit-complete__manual .visit-check').boundingBox();
  if (manual) {
    expect(manual.height, `${label} Täytä manuaalisesti height`).toBeGreaterThanOrEqual(44);
  }
  for (const target of [page.locator('.visit-trip__row .visit-check'), completeButton(page)]) {
    await target.scrollIntoViewIfNeeded();
    const shown = await target.boundingBox();
    if (!shown) {
      throw new Error(`${label}: a target is not rendered.`);
    }
    expect(shown.y, label).toBeGreaterThanOrEqual(0);
    expect(shown.y + shown.height, label).toBeLessThanOrEqual(viewport.height);
  }
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
}

test('the completion keeps Kirjaa matka and the button usable on every phone', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of mobileViewports) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Merkitse toteutuneeksi');
    await expect(page.getByLabel('Kirjaa matka')).toBeChecked();
    await expectCompletionUsable(page, viewport, `complete ${size} default`);

    // Only the kilometres of the chosen route are shown beside Kirjaa matka.
    await chooseVisit(page, viewport, 'Asiakaskäynti');
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('17,1 km');
    await expect(page.getByLabel('Reitti', { exact: true })).toBeVisible();
    await expectCompletionUsable(page, viewport, `complete ${size} with a route`);

    // Kirjaa matka alone closes the route choice.
    await page.getByLabel('Kirjaa matka').uncheck();
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('');
    await expect(page.getByLabel('Reitti', { exact: true })).toHaveCount(0);
    await expectCompletionUsable(page, viewport, `complete ${size} travel off`);

    // The manual flow is not the first screen; its size is logged for the report.
    await page.getByLabel('Täytä manuaalisesti').check();
    const manual = await measured(page, `complete ${size} manual`);
    console.log(`complete ${size} manual: save bottom ${Math.round(manual.save.y + manual.save.height)}, scrollable ${manual.scrollable}`);
    expect(manual.wide, `complete ${size} manual`).toBeLessThanOrEqual(0);
  }
});

test('a planned visit is completed with or without the route shown beside Kirjaa matka', async ({ page }) => {
  test.setTimeout(120000);
  for (const viewport of [{ width: 390, height: 844 }, desktop]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);

    await openMode(page, 'Merkitse toteutuneeksi');
    await chooseVisit(page, viewport, 'Asiakaskäynti');
    await expect(page.getByRole('button', { name: /Lisävalinnat/ })).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByLabel('Kirjaa matka'), size).toHaveAccessibleDescription('17,1 km');
    await completeButton(page).click();
    await expect(page.getByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeFocused();
    await expect(page.getByRole('status')).toContainText('Matka kirjattiin: Hilman apteekkikäynti · 17,1 km.');

    // A home service: one click turns travel off.
    await openMode(page, 'Merkitse toteutuneeksi');
    await chooseVisit(page, viewport, 'Asennustyö');
    await page.getByLabel('Kirjaa matka').uncheck();
    const startToggle = completionForm(page).getByRole('button', { name: /Alkamisaika/ });
    if ((await startToggle.getAttribute('aria-expanded')) !== 'true') {
      await startToggle.click();
    }
    await page.getByLabel('Kirjoita aika: Alkamisaika').fill('1000');
    await page.getByLabel('Kirjoita aika: Alkamisaika').press('Escape');
    await completeButton(page).click();
    await expect(page.getByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeFocused();
    await expect(page.getByRole('status')).toContainText('Matkaa ei kirjattu.');
  }
});

test('the quick entry notice about details of Laajanäkymä keeps the save button on a 320x568 screen', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await openMode(page, 'Laajanäkymä');
  await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
  await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
  await page.getByRole('button', { name: /Lisävalinnat/ }).click();
  await page.getByLabel('Kiireellisyys').selectOption('1');
  await page.locator('.visit-modes').getByRole('button', { name: 'Pikamerkintä' }).click();
  const quick = page.getByRole('form', { name: 'Pikamerkintä' });
  const save = quick.getByRole('button', { name: 'Tallenna käynti', exact: true });

  await save.click();

  await expect(quick.getByRole('status')).toContainText('Laajanäkymän tiedot');
  // The notice makes the page taller than the screen, so the button had to be brought into view.
  expect(await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight)).toBeGreaterThan(0);
  await expect(save).toBeInViewport({ ratio: 1 });
  const shown = await save.boundingBox();
  if (!shown) {
    throw new Error('The save button is not rendered.');
  }
  expect(shown.y + shown.height).toBeLessThanOrEqual(568);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test('capture screenshots of the GUI-04 states', async ({ page }) => {
  test.setTimeout(300000);
  const problems = watchErrors(page);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui04');

  async function capture(name: string, fullPage = false) {
    if (fullPage) {
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    }
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled', fullPage });
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const viewport of [desktop, { width: 390, height: 844 }, { width: 320, height: 568 }]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);

    // Detailed view: the route menu, the errand search of a manual route and the added errand.
    await openMode(page, 'Laajanäkymä');
    await capture(`detailed-default-${size}`);
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await expect(page.getByLabel('Reitti', { exact: true })).toBeVisible();
    await capture(`detailed-route-menu-${size}`, true);
    await page.getByLabel('Reitti', { exact: true }).selectOption({ label: 'Manuaalinen reitti' });
    await page.getByLabel('Määränpää', { exact: true }).selectOption({ label: 'Lisää uusi kohde…' });
    await expect(page.getByRole('group', { name: 'Lisää uusi kohde' })).toBeVisible();
    await page.getByLabel('Asiointikohde', { exact: true }).fill('apteekki');
    await page.getByRole('button', { name: 'Hae', exact: true }).click();
    await expect(page.getByRole('group', { name: 'Hakutulokset' })).toBeVisible();
    await expect(page.getByText('Esikatselu: esimerkkitulokset. Google Maps ei ole vielä käytössä.')).toBeVisible();
    await capture(`detailed-search-results-${size}`, true);
    await page.getByRole('group', { name: 'Hakutulokset' }).getByRole('button').first().click();
    await page.getByRole('button', { name: 'Lisää kohde', exact: true }).click();
    await expect(page.getByLabel('Määränpää', { exact: true })).toHaveValue('Esimerkkiapteekki');
    await expect(page.getByLabel('Tallenna vakioreitiksi')).toBeDisabled();
    await capture(`detailed-route-confirmation-${size}`, true);

    // Completion of a planned visit.
    await openMode(page, 'Merkitse toteutuneeksi');
    await capture(`complete-default-${size}`);
    await chooseVisit(page, viewport, 'Asiakaskäynti');
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('17,1 km');
    await capture(`complete-trip-on-${size}`);
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await capture(`complete-options-open-${size}`, true);
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await page.getByLabel('Kirjaa matka').uncheck();
    await capture(`complete-trip-off-${size}`);
    await completeButton(page).click();
    await expect(page.getByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeVisible();
    await capture(`complete-confirmation-${size}`);

    // Completion filled by hand.
    await openMode(page, 'Merkitse toteutuneeksi');
    await page.getByLabel('Täytä manuaalisesti').check();
    await capture(`complete-manual-${size}`);
    await completeButton(page).click();
    await expect(page.getByText('Valitse asiakas.', { exact: true })).toBeVisible();
    await capture(`complete-manual-errors-${size}`, true);
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('10,6 km');
    await capture(`complete-manual-client-${size}`, true);
  }
  expect(problems).toEqual([]);
});
