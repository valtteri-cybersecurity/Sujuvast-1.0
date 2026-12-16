import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

const mobileViewports = [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
  { width: 412, height: 915 },
  { width: 430, height: 932 },
];
const desktop = { width: 1440, height: 1024 };
const allViewports = [...mobileViewports, desktop];

// 12:30 on Tuesday 8 December 2026 in Helsinki. The preview visits are placed relative to it.
const NOW = new Date('2026-12-08T10:30:00Z');

type ModeName = 'Laajanäkymä' | 'Merkitse toteutuneeksi';
const modes: { name: ModeName; save: string; id: string }[] = [
  { name: 'Laajanäkymä', save: 'Tallenna käynti', id: 'detailed' },
  { name: 'Merkitse toteutuneeksi', save: 'Merkitse toteutuneeksi', id: 'complete' },
];

function isMobile(viewport: { width: number }) {
  return viewport.width < 1024;
}

async function box(locator: Locator) {
  const result = await locator.boundingBox();
  if (!result) {
    throw new Error('Element is not rendered.');
  }
  return result;
}

function form(page: Page, mode: ModeName) {
  return page.getByRole('form', { name: mode });
}

function saveButton(page: Page, mode: ModeName) {
  let save = '';
  for (const item of modes) {
    if (item.name === mode) {
      save = item.save;
    }
  }
  return form(page, mode).getByRole('button', { name: save, exact: true });
}

async function openMode(page: Page, mode: ModeName) {
  await page.clock.setFixedTime(NOW);
  await page.goto('/luo-kaynti');
  await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
  await expect(form(page, mode)).toBeVisible();
  if (mode === 'Merkitse toteutuneeksi') {
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
  }
}

async function chooseFirstVisit(page: Page, viewport: { width: number }, title = 'Asiakaskäynti') {
  if (isMobile(viewport)) {
    await page.locator('#complete-visit-toggle').click();
  }
  await page.locator('.visit-pick', { hasText: title }).click();
}

async function expectNoBottomBar(page: Page) {
  await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toHaveCount(0);
  const reserved = await page.locator('.app-workspace').evaluate((element) => window.getComputedStyle(element).paddingBottom);
  expect(reserved).toBe('0px');
}

/**
 * Laajanäkymä and the completion may scroll vertically (approved); the save button is still
 * reached by scrolling and then shown whole. Horizontal overflow is checked separately.
 */
async function expectSaveReachable(page: Page, mode: ModeName, height: number, label: string) {
  const save = saveButton(page, mode);
  await save.scrollIntoViewIfNeeded();
  const shown = await box(save);
  const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  console.log(`${label}: save bottom ${Math.round(shown.y + shown.height)}, screen ${height}, scrollable ${scrollable}`);
  expect(shown.y, label).toBeGreaterThanOrEqual(0);
  expect(shown.y + shown.height, label).toBeLessThanOrEqual(height);
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
}

/** The whole form is on the first screen, which cannot even be scrolled. */
async function expectWholeFormOnScreen(page: Page, mode: ModeName, height: number, label: string) {
  const save = await box(saveButton(page, mode));
  const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  console.log(`${label}: save bottom ${Math.round(save.y + save.height)}, screen ${height}, scrollable ${scrollable}`);
  expect(await page.evaluate(() => window.scrollY), label).toBe(0);
  expect(save.y + save.height, label).toBeLessThanOrEqual(height);
  expect(scrollable, label).toBeLessThanOrEqual(0);
}

function routeMenu(page: Page) {
  return page.getByLabel('Reitti', { exact: true });
}

async function expectNoHorizontalOverflow(page: Page, label: string) {
  const overflowing = await page.evaluate(() => {
    const names: string[] = [];
    if (document.documentElement.scrollWidth > window.innerWidth) {
      names.push('document');
    }
    for (const element of Array.from(document.querySelectorAll('button, input, select, textarea, label'))) {
      const rect = element.getBoundingClientRect();
      if (rect.width > 1 && !element.closest('.mobile-drawer-layer')) {
        if (rect.left < -0.5 || rect.right > window.innerWidth + 0.5) {
          names.push(element.outerHTML.slice(0, 80));
        }
      }
    }
    return names;
  });
  expect(overflowing, label).toEqual([]);
}

async function expectTouchTargets(page: Page, selector: string, width: number, label: string) {
  let minimum = 47.5;
  if (width <= 320) {
    minimum = 43.5;
  }
  for (const control of await page.locator(selector).all()) {
    const size = await box(control);
    const name = await control.evaluate((element) => element.outerHTML.slice(0, 60));
    expect(size.height, `${label} ${name}`).toBeGreaterThanOrEqual(minimum);
    expect(size.width, `${label} ${name}`).toBeGreaterThanOrEqual(minimum);
  }
}

const touchSelector = '.visit-page button:visible, .visit-page .visit-control:visible, .visit-receipt__button:visible';

async function expectMenuInside(page: Page, panel: Locator, viewport: { width: number; height: number }, label: string) {
  const menu = await box(panel);
  let top = 0;
  if (isMobile(viewport)) {
    const header = await box(page.locator('.mobile-header'));
    top = header.y + header.height - 0.5;
  }
  expect(menu.y, label).toBeGreaterThanOrEqual(top);
  expect(menu.y + menu.height, label).toBeLessThanOrEqual(viewport.height + 0.5);
  expect(menu.x, label).toBeGreaterThanOrEqual(0);
  expect(menu.x + menu.width, label).toBeLessThanOrEqual(viewport.width);
}

test('both modes have no bottom bar, reach the save button and keep large controls', async ({ page }) => {
  test.setTimeout(240000);
  for (const mode of modes) {
    for (const viewport of allViewports) {
      const label = `${mode.id} ${viewport.width}x${viewport.height}`;
      await page.setViewportSize(viewport);
      await openMode(page, mode.name);
      await expectNoBottomBar(page);
      // GUI-08: the default detailed view fits the first screen of a phone again; the completion
      // is still reached by scrolling.
      if (isMobile(viewport) && mode.name === 'Laajanäkymä') {
        await expectWholeFormOnScreen(page, mode.name, viewport.height, `${label} default`);
      } else if (isMobile(viewport)) {
        await expectSaveReachable(page, mode.name, viewport.height, `${label} default`);
      }
      await expectNoHorizontalOverflow(page, label);
      await expectTouchTargets(page, touchSelector, viewport.width, label);
    }
  }
});

test('the save button is reached and nothing overflows after the client, service or visit is chosen', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of mobileViewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);

    await openMode(page, 'Laajanäkymä');
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await expect(page.getByLabel('Hinta €/h')).toHaveValue('32,00');
    await expectWholeFormOnScreen(page, 'Laajanäkymä', viewport.height, `detailed ${label} selected`);
    const start = await box(page.getByRole('button', { name: /Alkamisaika/ }));
    const end = await box(page.getByRole('button', { name: /Päättymisaika/ }));
    expect(Math.abs(start.y - end.y), label).toBeLessThan(1);
    await expectNoHorizontalOverflow(page, label);

    await openMode(page, 'Merkitse toteutuneeksi');
    await chooseFirstVisit(page, viewport);
    await expect(page.locator('#complete-visit-toggle')).toContainText('Asiakaskäynti');
    await expect(page.locator('#complete-visit-panel')).toBeHidden();
    await expectSaveReachable(page, 'Merkitse toteutuneeksi', viewport.height, `complete ${label} selected`);
    await expectNoHorizontalOverflow(page, label);
  }
});

async function openTimeChoices(toggle: Locator) {
  // The start of the detailed view is open on a wide screen, as in quick entry.
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') {
    await toggle.click();
  }
}

test('time menus of both modes float on compact screens and stay fully on screen', async ({ page }) => {
  test.setTimeout(240000);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const mode of modes) {
    for (const viewport of mobileViewports) {
      await page.setViewportSize(viewport);
      for (const field of ['Alkamisaika', 'Päättymisaika']) {
        const label = `${mode.id} ${field} ${viewport.width}x${viewport.height}`;
        await openMode(page, mode.name);
        if (mode.name === 'Merkitse toteutuneeksi') {
          await chooseFirstVisit(page, viewport);
        }
        const formHeight = (await box(form(page, mode.name))).height;
        const toggle = form(page, mode.name).getByRole('button', { name: new RegExp(field) });
        await toggle.click();
        const panel = page.locator('.visit-time__panel:visible');
        await expect(panel, label).toHaveCount(1);
        expect((await box(form(page, mode.name))).height, label).toBeCloseTo(formHeight, 0);
        await expectMenuInside(page, panel, viewport, `${label} hours`);
        await page.getByRole('button', { name: '12:00', exact: true }).click();
        await expectMenuInside(page, panel, viewport, `${label} minutes`);
        await expectTouchTargets(page, '.visit-time__hours button:visible, .visit-time__back', viewport.width, label);
        await page.getByRole('button', { name: '12:15', exact: true }).click();
        await expect(panel).toHaveCount(0);
        await expect(toggle).toContainText('12:15');
        await expect(toggle).toBeFocused();
      }
    }
  }
});

test('time fields of both modes use the inline choices of quick entry on the desktop', async ({ page }) => {
  await page.setViewportSize(desktop);
  for (const mode of modes) {
    for (const field of ['Alkamisaika', 'Päättymisaika']) {
      const label = `${mode.id} ${field}`;
      await openMode(page, mode.name);
      if (mode.name === 'Merkitse toteutuneeksi') {
        await chooseFirstVisit(page, desktop);
      }
      const toggle = form(page, mode.name).getByRole('button', { name: new RegExp(field) });
      await openTimeChoices(toggle);
      // The detailed view shares one set of choices between the times (GUI-08); the completion
      // keeps one for each time.
      const panel = page.locator(`#${await toggle.getAttribute('aria-controls')}`);
      await expect(panel, label).toBeVisible();
      await expect(panel, label).toHaveCSS('position', 'static');
      const card = await box(page.locator('.visit-card'));
      const menu = await box(panel);
      expect(menu.x, label).toBeGreaterThanOrEqual(card.x);
      expect(menu.x + menu.width, label).toBeLessThanOrEqual(card.x + card.width);
      await panel.getByRole('button', { name: '12:00', exact: true }).click();
      await panel.getByRole('button', { name: '12:15', exact: true }).click();
      await expect(toggle).toContainText('12:15');
      await expect(toggle).toHaveAttribute('aria-expanded', 'false');
      await expect(toggle).toBeFocused();
    }
  }
});

test('a safe-area inset at 320x568 keeps the actions and menus above it', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  for (const mode of modes) {
    await openMode(page, mode.name);
    await page.addStyleTag({ content: ':root { --safe-area-bottom: 34px !important; }' });
    const reserved = await page.locator('.app-workspace').evaluate((element) => window.getComputedStyle(element).paddingBottom);
    expect(reserved, mode.id).toBe('34px');
    await page.evaluate(() => window.scrollTo({ top: document.body.scrollHeight, behavior: 'instant' }));
    const save = await box(saveButton(page, mode.name));
    expect(save.y + save.height, mode.id).toBeLessThanOrEqual(568 - 34);
    await form(page, mode.name).getByRole('button', { name: /Päättymisaika/ }).click();
    const menu = await box(page.locator('.visit-time__panel:visible'));
    expect(menu.y + menu.height, mode.id).toBeLessThanOrEqual(568 - 34);
  }
});

test('the detailed view validates, focuses the first error and saves only the plan', async ({ page }) => {
  for (const viewport of [{ width: 390, height: 844 }, desktop]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Laajanäkymä');
    await saveButton(page, 'Laajanäkymä').click();
    await expect(page.getByText('Valitse asiakas.', { exact: true })).toBeVisible();
    await expect(page.getByText('Valitse palvelu.', { exact: true })).toBeVisible();
    await expect(page.getByLabel('Asiakas', { exact: true })).toBeFocused();
    await expect(page.getByLabel('Asiakas', { exact: true })).toHaveAttribute('aria-describedby', 'visit-client-error');

    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('2');
    await form(page, 'Laajanäkymä').getByRole('button', { name: /Päättymisaika/ }).click();
    await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1130');
    await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
    await expect(page.locator('.visit-duration')).toContainText('2 h 30 min');
    // Tulos: 45,50 €/h for 2 h 30 min.
    await expect(page.locator('.visit-summary')).toContainText('Tulos 113,75 €');

    // Kirjaa matka is checked and shows the route outside Lisävalinnat, with only its kilometres
    // beside the box. The home visit of the client is chosen first.
    const options = page.getByRole('button', { name: /Lisävalinnat/ });
    await expect(options).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByLabel('Kirjaa matka')).toBeChecked();
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('10,6 km');
    await expect(routeMenu(page)).toBeVisible();
    await expect(routeMenu(page).locator('option:checked')).toHaveText('Kotikäynti');
    // The home visit becomes an editable copy: from home to the client and back.
    await routeMenu(page).selectOption({ label: 'Manuaalinen reitti' });
    await expect(page.getByLabel('Lähtöpaikka', { exact: true })).toHaveValue('Koti');
    await expect(page.getByLabel('Määränpää', { exact: true })).toHaveValue('Esimerkkiasiakas 1');
    await page.getByRole('button', { name: 'Lisää välikohde' }).click();
    await expect(page.getByLabel('Välikohde 1', { exact: true })).toBeFocused();
    await page.getByLabel('Välikohde 1', { exact: true }).selectOption('Hilman lähikauppa');
    await page.getByRole('button', { name: 'Poista välikohde 1' }).click();
    await expect(page.getByLabel('Välikohde 1', { exact: true })).toHaveCount(0);
    await expect(page.getByLabel('Määränpää', { exact: true })).toBeFocused();
    await expect(page.getByLabel('Tallenna vakioreitiksi')).toBeDisabled();

    // Lisävalinnat holds the priority and the description, never the route.
    await options.click();
    await expect(page.locator('#visit-options-panel').getByLabel('Reitti', { exact: true })).toHaveCount(0);
    await page.getByLabel('Kiireellisyys').selectOption('1');
    await page.getByLabel('Työn kuvaus').fill('Synteettinen työn kuvaus');
    await expectNoHorizontalOverflow(page, label);
    await expectTouchTargets(page, touchSelector, viewport.width, `${label} sections open`);

    await saveButton(page, 'Laajanäkymä').click();
    await expect(page.getByRole('heading', { name: 'Käynti tallennettu' })).toBeFocused();
    await expect(page.getByRole('status')).toContainText('tietoja ei tallennettu palvelimelle');
    await expect(page.getByRole('status')).toContainText('Esikatselu ehdottaa valittua reittiä');
  }
});

test('the completion view validates times, extra options and completes a visit', async ({ page }) => {
  for (const viewport of [{ width: 390, height: 844 }, desktop]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Merkitse toteutuneeksi');

    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByText('Valitse käynti.', { exact: true })).toBeVisible();
    if (isMobile(viewport)) {
      await expect(page.locator('#complete-visit-toggle')).toBeFocused();
    } else {
      await expect(page.locator('.visit-pick').first()).toBeFocused();
    }

    // A visit planned without a time leaves the start time, and so the end of an earlier day, empty.
    await chooseFirstVisit(page, viewport, 'Asennustyö');
    await expect(page.getByLabel('Alkamispäivä')).toHaveValue('2026-12-06');
    await expect(page.getByRole('button', { name: /Alkamisaika/ })).toContainText('--:--');
    await expect(page.getByLabel('Päättymispäivä')).toHaveValue('');
    await expect(page.getByRole('button', { name: /Päättymisaika/ })).toContainText('--:--');
    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByText('Anna alkamisaika, esimerkiksi 09:00.')).toBeVisible();
    // As in quick entry: a compact screen focuses the closed field, a wide one its open input.
    if (isMobile(viewport)) {
      await expect(page.getByRole('button', { name: /Alkamisaika/ })).toBeFocused();
    } else {
      await expect(page.getByLabel('Kirjoita aika: Alkamisaika')).toBeFocused();
    }
    // Once the start is known, the end is the start plus the usual length of the service.
    if (isMobile(viewport)) {
      await page.getByRole('button', { name: /Alkamisaika/ }).click();
    }
    await page.getByLabel('Kirjoita aika: Alkamisaika').fill('1000');
    await page.getByLabel('Kirjoita aika: Alkamisaika').press('Escape');
    await expect(page.getByLabel('Päättymispäivä')).toHaveValue('2026-12-06');
    await expect(page.getByRole('button', { name: /Päättymisaika/ })).toContainText('11:30');
    // Tulos uses the price of the planned visit: 45,50 €/h for 1 h 30 min.
    await expect(page.locator('.visit-summary')).toContainText('Kesto 1 h 30 min');
    await expect(page.locator('.visit-summary')).toContainText('Tulos 68,25 €');

    // A visit of an earlier day ends as planned. The end may not be in the future or before the start.
    await chooseFirstVisit(page, viewport, 'Asiakaskäynti');
    await expect(page.getByRole('button', { name: /Alkamisaika/ })).toContainText('14:00');
    await expect(page.getByLabel('Päättymispäivä')).toHaveValue('2026-12-07');
    await expect(page.getByRole('button', { name: /Päättymisaika/ })).toContainText('15:00');
    await expect(page.locator('.visit-duration')).toContainText('1 h');
    await expect(page.locator('.visit-summary')).toContainText('Tulos 32,00 €');
    await page.getByLabel('Päättymispäivä').fill('2026-12-08');
    await page.getByRole('button', { name: /Päättymisaika/ }).click();
    await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1300');
    await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByText('Päättymisaika ei voi olla tulevaisuudessa.')).toBeVisible();
    await page.getByLabel('Päättymispäivä').fill('2026-12-07');
    await page.getByRole('button', { name: /Päättymisaika/ }).click();
    await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1330');
    await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByText('Päättymisajan on oltava alkamisajan jälkeen.')).toBeVisible();
    await page.getByRole('button', { name: /Päättymisaika/ }).click();
    await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1545');
    await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
    await expect(page.locator('.visit-duration')).toContainText('1 h 45 min');
    await expect(page.locator('.visit-summary')).toContainText('Tulos 56,00 €');

    // Kirjaa matka is on and visible while the options are closed, with the kilometres of the
    // route chosen at planning beside it.
    await expect(page.getByLabel('Kirjaa matka')).toBeVisible();
    await expect(page.getByLabel('Kirjaa matka')).toBeChecked();
    await expect(page.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('17,1 km');

    // VisitReceiptsSection opens the current ReceiptForm from Lisää kuitti.
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await page.getByRole('button', { name: 'Lisää kuitti', exact: true }).click();

    // Protected receipt fields are unavailable in the preview.
    await expect(page.getByLabel('Ostopaikka')).toHaveCount(0);
    await expect(page.locator('#receipt-camera')).toHaveCount(0);
    await expect(page.locator('#receipt-file')).toHaveCount(0);

    await page.getByLabel('Summa (€)').fill('12,50');
    await page.getByRole('button', { name: 'Lisää kuitti käynnille', exact: true }).click();
    await expect(page.getByRole('list', { name: 'Käynnin kuitit' })).toContainText('12,50');

    // Removing a draft receipt must not leave it linked.
    await page.getByRole('button', { name: 'Poista kuitti 1' }).click();
    await expect(page.getByRole('list', { name: 'Käynnin kuitit' })).toHaveCount(0);

    await page.getByRole('button', { name: 'Lisää kuitti', exact: true }).click();
    await page.getByLabel('Summa (€)').fill('12,50');
    await page.getByRole('button', { name: 'Lisää kuitti käynnille', exact: true }).click();
    await expect(page.getByRole('list', { name: 'Käynnin kuitit' })).toContainText('12,50');

    await page.getByRole('button', { name: /Lisävalinnat/ }).click();

    // A manual route copied from the planned one: an empty stop and wrong kilometres are
    // reported, and the first of them is focused.
    await routeMenu(page).selectOption({ label: 'Manuaalinen reitti' });
    await page.getByRole('button', { name: 'Lisää välikohde' }).click();
    await page.getByLabel('Osuus 1: kilometrit').fill('4,567');
    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByText('Valitse välikohde.')).toBeVisible();
    await expect(page.getByText('Anna kilometrit numerona, esimerkiksi 4,8.')).toBeVisible();
    await expect(page.getByLabel('Välikohde 3', { exact: true })).toBeFocused();
    await page.getByRole('button', { name: 'Poista välikohde 3' }).click();
    await page.getByLabel('Osuus 1: kilometrit').fill('4,8');
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await expectNoHorizontalOverflow(page, label);
    await expectTouchTargets(page, touchSelector, viewport.width, `${label} options open`);

    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await expect(page.getByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeFocused();
    const status = page.getByRole('status');
    await expect(status).toContainText('tietoja ei tallennettu palvelimelle');
    await expect(status).toContainText('Kuitti tallennettu.');
    // 4,8 km typed for the first leg, the other legs as planned: 3,1 + 3,4 + 5,4 km.
    await expect(status).toContainText(
      'Matka kirjattiin: Koti → Esimerkkiasiakas 1 → Hilman apteekki → Esimerkkiasiakas 1 → Koti · 16,7 km.',
    );
  }
});

const allModes = ['Pikamerkintä', 'Laajanäkymä', 'Merkitse toteutuneeksi'];

async function openAnyMode(page: Page, mode: string) {
  await page.clock.setFixedTime(NOW);
  await page.goto('/luo-kaynti');
  if (mode !== 'Pikamerkintä') {
    await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
  }
  await expect(page.getByRole('form', { name: mode })).toBeVisible();
  if (mode === 'Merkitse toteutuneeksi') {
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
  }
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
}

async function styleOf(locator: Locator) {
  return locator.evaluate((element) => {
    const style = window.getComputedStyle(element);
    return {
      fontFamily: style.fontFamily,
      fontSize: style.fontSize,
      fontWeight: style.fontWeight,
      lineHeight: style.lineHeight,
      color: style.color,
      borderRadius: style.borderRadius,
      padding: style.padding,
      border: `${style.borderTopWidth} ${style.borderTopStyle} ${style.borderTopColor}`,
      background: `${style.backgroundColor} ${style.backgroundImage}`,
      minHeight: style.minHeight,
      gap: `${style.rowGap} ${style.columnGap}`,
    };
  });
}

async function frameOf(page: Page, mode: string, width: number) {
  const boxes: Record<string, unknown> = {};
  for (const selector of ['.mobile-header', '.desktop-sidebar', '.app-topbar', '.page-header', '.visit-modes']) {
    const element = page.locator(selector).first();
    if ((await element.count()) > 0 && (await element.isVisible())) {
      boxes[selector] = await box(element);
    }
  }
  const card = await box(page.locator('.visit-card'));
  boxes.card = { x: card.x, y: card.y, width: card.width };
  const saveLocator = page.getByRole('form', { name: mode }).locator('.visit-form__save');
  const save = await box(saveLocator);
  boxes.save = { width: save.width, height: save.height };
  // The icon is shown at every size and the name stays on one line, as in quick entry.
  const saveIcon = saveLocator.locator('.button__icon');
  await expect(saveIcon, `${mode} ${width} save icon`).toBeVisible();
  const icon = await box(saveIcon);
  boxes.saveIcon = { width: icon.width, height: icon.height };
  const label = await box(saveLocator.locator('.button__label'));
  boxes.saveLabelHeight = label.height;
  const labelLine = await saveLocator.locator('.button__label').evaluate((element) => {
    return parseFloat(window.getComputedStyle(element).lineHeight);
  });
  expect(label.height, `${mode} ${width} save name on one line`).toBeLessThan(labelLine * 1.5);

  const styles: Record<string, unknown> = {
    card: await styleOf(page.locator('.visit-card')),
    form: await styleOf(page.getByRole('form', { name: mode })),
    activeMode: await styleOf(page.locator('.visit-modes__button[aria-pressed="true"]')),
    otherMode: await styleOf(page.locator('.visit-modes__button[aria-pressed="false"]').first()),
    sectionTitle: await styleOf(page.locator('.form-section__title').first()),
    timeToggle: await styleOf(page.locator('.visit-time__toggle').first()),
    actions: await styleOf(page.locator('.action-bar')),
  };
  const saveStyle = await styleOf(page.locator('.visit-form__save'));
  // Below 360px the long completion name needs a narrower side padding; see visitModes.css.
  if (mode === 'Merkitse toteutuneeksi' && width < 360) {
    saveStyle.padding = 'skipped';
  }
  styles.save = saveStyle;
  if (await page.locator('.visit-note__toggle:not(.visit-disclosure)').isVisible()) {
    styles.note = await styleOf(page.locator('.visit-note__toggle:not(.visit-disclosure)'));
  } else {
    styles.note = await styleOf(page.locator('#visit-note'));
  }
  return { boxes, styles };
}

test('the three modes share the frame and the look of quick entry', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of allViewports) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    const frames: Record<string, Awaited<ReturnType<typeof frameOf>>> = {};
    for (const mode of allModes) {
      await openAnyMode(page, mode);
      frames[mode] = await frameOf(page, mode, viewport.width);
    }
    for (const mode of ['Laajanäkymä', 'Merkitse toteutuneeksi']) {
      expect(frames[mode].boxes, `${mode} ${size} boxes`).toEqual(frames['Pikamerkintä'].boxes);
      const expected: Record<string, unknown> = { ...frames['Pikamerkintä'].styles, save: frames[mode].styles.save };
      const actual: Record<string, unknown> = { ...frames[mode].styles };
      // GUI-08: from 1024px the controls of quick entry and the detailed view are a size larger
      // and the completion keeps its own, so there only the frame around the form is compared.
      // On the narrowest phones the detailed view's note button shares its row (see below).
      const different: string[] = [];
      if (mode === 'Merkitse toteutuneeksi' && !isMobile(viewport)) {
        different.push('form', 'sectionTitle', 'timeToggle', 'note');
      }
      if (mode === 'Laajanäkymä' && viewport.width < 360) {
        different.push('note');
      }
      for (const name of different) {
        delete expected[name];
        delete actual[name];
      }
      // GUI-03B-R01: from 1024px the detailed view has more parts, so they are 16px apart instead
      // of 20px, to fit the screen. The rest of the look of the form is the same as quick entry.
      if (mode === 'Laajanäkymä' && viewport.width >= 1024) {
        const quickForm = { ...(expected.form as Record<string, string>) };
        const detailedForm = { ...(actual.form as Record<string, string>) };
        expect(quickForm.gap, `${size} quick entry gap`).toBe('20px 20px');
        expect(detailedForm.gap, `${size} detailed gap`).toBe('16px 16px');
        delete quickForm.gap;
        delete detailedForm.gap;
        expected.form = quickForm;
        actual.form = detailedForm;
      }
      expect(actual, `${mode} ${size} styles`).toEqual(expected);
      const quickSave = { ...(frames['Pikamerkintä'].styles.save as Record<string, string>) };
      const modeSave = frames[mode].styles.save as Record<string, string>;
      if (modeSave.padding === 'skipped') {
        quickSave.padding = 'skipped';
      }
      expect(modeSave, `${mode} ${size} save`).toEqual(quickSave);
    }

    // Every collapsible row looks like the note button of quick entry. GUI-08: on the narrowest
    // phones the detailed view puts two of them side by side with a smaller name, and from 1024px
    // its rows are a size larger with the rest of its controls (checked in gui08.spec.ts).
    for (const mode of ['Laajanäkymä', 'Merkitse toteutuneeksi']) {
      if (mode === 'Laajanäkymä' && (viewport.width < 360 || !isMobile(viewport))) {
        continue;
      }
      await openAnyMode(page, mode);
      const row = await styleOf(page.locator('.visit-disclosure').first());
      if (isMobile(viewport)) {
        const note = await styleOf(page.locator('.visit-note__toggle:not(.visit-disclosure)'));
        expect(row, `${mode} ${size} collapsible row`).toEqual(note);
      } else {
        await openAnyMode(page, 'Pikamerkintä');
        await page.setViewportSize({ width: 390, height: 844 });
        const note = await styleOf(page.locator('.visit-note__toggle'));
        // GUI-R01: on the desktop the row has the shared desktop control height; the rest of its
        // look is that of the phone's note button.
        expect(row.minHeight, `${mode} ${size} collapsible row height`).toBe('56px');
        expect({ ...row, minHeight: 'shared' }, `${mode} ${size} collapsible row`).toEqual({ ...note, minHeight: 'shared' });
        await page.setViewportSize(viewport);
      }
    }
  }
});

type Box = { x: number; y: number; width: number; height: number };

// Runs in the page: the two frame styles the new modes change on the desktop.
function frameStyle() {
  return {
    bodyOverflowX: window.getComputedStyle(document.body).overflowX,
    shellBackground: window.getComputedStyle(document.querySelector('.app-shell') as Element).backgroundImage,
  };
}

async function sidebarLayout(page: Page) {
  const boxes: Box[] = [await box(page.locator('.desktop-sidebar'))];
  const parts = page.locator('.desktop-sidebar .nav-item, .desktop-sidebar__brand, .desktop-sidebar__lily');
  const count = await parts.count();
  for (let index = 0; index < count; index += 1) {
    boxes.push(await box(parts.nth(index)));
  }
  return boxes;
}

// A scrolled page can stop at a fraction of a pixel, so positions may differ by less than one.
function expectSameSidebar(actual: Box[], expected: Box[], label: string) {
  expect(actual.length, label).toBe(expected.length);
  for (let index = 0; index < expected.length; index += 1) {
    for (const key of ['x', 'y', 'width', 'height'] as const) {
      expect(Math.abs(actual[index][key] - expected[index][key]), `${label}: part ${index} ${key}`).toBeLessThan(1);
    }
  }
}

async function scrollToBottom(page: Page) {
  const scrolled = await page.evaluate(() => {
    const root = document.documentElement;
    window.scrollTo({ top: root.scrollHeight, behavior: 'instant' });
    return { scrollY: window.scrollY, room: root.scrollHeight - window.innerHeight };
  });
  expect(scrolled.room, 'the page is taller than the screen').toBeGreaterThan(0);
  expect(scrolled.scrollY).toBeGreaterThanOrEqual(scrolled.room - 1);
}

test('the desktop sidebar covers the whole height when a new mode scrolls', async ({ page }) => {
  test.setTimeout(120000);
  for (const viewport of [desktop, { width: 1024, height: 768 }]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);

    // GUI-R01: the shared app shell gives every page the same frame: the page only clips its
    // horizontal overflow, so the sticky sidebar works on every page, and the sidebar column
    // keeps its colour below the sidebar. Home is the reference.
    const sharedFrame = { bodyOverflowX: 'clip', shellBackground: expect.stringContaining('linear-gradient') };
    await page.goto('/etusivu');
    await expect(page.locator('.app-shell')).toBeVisible();
    expect(await page.evaluate(frameStyle), `home ${size}`).toEqual(sharedFrame);
    const home = await sidebarLayout(page);

    await openAnyMode(page, 'Pikamerkintä');
    expect(await page.evaluate(frameStyle), `quick ${size}`).toEqual(sharedFrame);
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    // At the top the sidebar fills the screen from its top edge to its bottom edge.
    const quick = await sidebarLayout(page);
    expect(quick[0].y).toBe(0);
    expect(quick[0].height).toBeGreaterThanOrEqual(viewport.height);
    expectSameSidebar(quick, home, `quick ${size} as on home`);
    // Quick entry fits on the larger desktop screen; where it does not, the sidebar stays in view.
    const quickRoom = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    if (quickRoom > 0) {
      await scrollToBottom(page);
      expectSameSidebar(await sidebarLayout(page), quick, `quick ${size} at the bottom`);
    }

    // The detailed view, with the start time open as in quick entry. GUI-R01: it fits on the
    // larger desktop screen; where it does not, the sidebar stays in view.
    await openMode(page, 'Laajanäkymä');
    expectSameSidebar(await sidebarLayout(page), quick, `detailed ${size} at the top`);
    const detailedRoom = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    if (detailedRoom > 0) {
      await scrollToBottom(page);
      expectSameSidebar(await sidebarLayout(page), quick, `detailed ${size} at the bottom`);
    }

    // The completion view with its extra options open.
    await openMode(page, 'Merkitse toteutuneeksi');
    await chooseFirstVisit(page, viewport);
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await routeMenu(page).selectOption({ label: 'Manuaalinen reitti' });
    await page.getByRole('button', { name: 'Lisää välikohde' }).click();
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    expectSameSidebar(await sidebarLayout(page), quick, `completion ${size} at the top`);
    await scrollToBottom(page);
    expectSameSidebar(await sidebarLayout(page), quick, `completion ${size} at the bottom`);
  }
});

test('capture screenshots of both modes', async ({ page }) => {
  test.setTimeout(240000);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui03bc');

  async function capture(name: string, fullPage = false) {
    if (fullPage) {
      // The whole page is captured from the top, where the fixed skip link stays hidden.
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
      await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    }
    await page.evaluate(async () => {
      await document.fonts.ready;
      for (const image of Array.from(document.images)) {
        await image.decode().catch(() => undefined);
      }
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled', fullPage });
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });

  // Tablet sizes are captured as well, for a visual check between the two layouts.
  for (const viewport of [...allViewports, { width: 768, height: 1024 }, { width: 1024, height: 768 }]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Laajanäkymä');
    await capture(`detailed-default-${size}`);
    await openMode(page, 'Merkitse toteutuneeksi');
    await capture(`complete-default-${size}`);
  }

  for (const viewport of [{ width: 320, height: 568 }, { width: 390, height: 844 }, desktop]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);

    // Detailed view
    await openMode(page, 'Laajanäkymä');
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await capture(`detailed-selected-${size}`);
    await openTimeChoices(form(page, 'Laajanäkymä').getByRole('button', { name: /Alkamisaika/ }));
    await capture(`detailed-time-menu-${size}`);
    await page.keyboard.press('Escape');
    const endToggle = form(page, 'Laajanäkymä').getByRole('button', { name: /Päättymisaika/ });
    const endPanel = page.locator(`#${await endToggle.getAttribute('aria-controls')}`);
    await endToggle.click();
    await endPanel.getByRole('button', { name: '11:00', exact: true }).click();
    await endPanel.getByRole('button', { name: '11:30', exact: true }).click();
    await saveButton(page, 'Laajanäkymä').scrollIntoViewIfNeeded();
    await capture(`detailed-save-visible-${size}`);
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await capture(`detailed-options-${size}`, true);
    await routeMenu(page).selectOption({ label: 'Manuaalinen reitti' });
    await page.getByRole('button', { name: 'Lisää välikohde' }).click();
    await page.getByLabel('Välikohde 1', { exact: true }).selectOption('Hilman lähikauppa');
    await capture(`detailed-stops-${size}`, true);
    await openMode(page, 'Laajanäkymä');
    await saveButton(page, 'Laajanäkymä').click();
    await capture(`detailed-errors-${size}`, true);

    // Completion view
    await openMode(page, 'Merkitse toteutuneeksi');
    if (isMobile(viewport)) {
      await page.locator('#complete-visit-toggle').click();
      await capture(`complete-visit-list-${size}`);
      await page.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
    } else {
      await page.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
    }
    await capture(`complete-selected-${size}`);
    await form(page, 'Merkitse toteutuneeksi').getByRole('button', { name: /Päättymisaika/ }).click();
    await capture(`complete-time-menu-${size}`);
    await page.keyboard.press('Escape');
    await saveButton(page, 'Merkitse toteutuneeksi').scrollIntoViewIfNeeded();
    await capture(`complete-save-visible-${size}`);
    await page.getByRole('button', { name: /Lisävalinnat/ }).click();
    await page.getByRole('button', { name: 'Lisää kuitti', exact: true }).click();

    // Protected receipt fields are unavailable in the preview.
    await expect(page.getByLabel('Ostopaikka')).toHaveCount(0);
    await expect(page.locator('#receipt-camera')).toHaveCount(0);
    await expect(page.locator('#receipt-file')).toHaveCount(0);

    await page.getByLabel('Summa (€)').fill('12,50');
    await page.getByRole('button', { name: 'Lisää kuitti käynnille', exact: true }).click();
    await expect(page.getByRole('list', { name: 'Käynnin kuitit' })).toContainText('12,50');
    await routeMenu(page).selectOption({ label: 'Manuaalinen reitti' });
    await page.getByLabel('Osuus 1: kilometrit').fill('4,8');
    await capture(`complete-options-${size}`, true);
    if (!isMobile(viewport)) {
      // What the screen shows at the bottom of the page, beside the sidebar.
      await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
      await capture(`complete-options-bottom-${size}`);
    }
    await openMode(page, 'Merkitse toteutuneeksi');
    await saveButton(page, 'Merkitse toteutuneeksi').click();
    await capture(`complete-errors-${size}`, true);
  }
});
