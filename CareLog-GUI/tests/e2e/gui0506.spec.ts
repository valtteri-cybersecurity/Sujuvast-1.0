import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-05/06: the client (Asiakkaat) and service (Palvelut) views on desktop and phone, sharing one
// in-memory preview data source with the visit views. A page load starts the preview data over,
// so each test moves inside the app after its first load.

test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

const desktop = { width: 1440, height: 900 };
const phones = [
  { width: 390, height: 844 },
  { width: 360, height: 800 },
];
const allScreens = [desktop, { width: 1920, height: 1080 }, { width: 1024, height: 768 }, ...phones];

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  const result = await locator.boundingBox();
  if (!result) {
    throw new Error('Element is not rendered.');
  }
  return result;
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

function isPhone(viewport: { width: number }) {
  return viewport.width < 1024;
}

function clientList(page: Page) {
  return page.getByRole('navigation', { name: 'Asiakaslista' });
}

function serviceList(page: Page) {
  return page.getByRole('navigation', { name: 'Palvelulista' });
}

/** The save button and everything above it are on the first screen, clear of the bottom bar. */
async function expectSaveOnFirstScreen(page: Page, label: string) {
  const save = page.getByRole('button', { name: 'Tallenna', exact: true });
  const saveBox = await box(save);
  let limit = page.viewportSize()?.height ?? 0;
  const bar = page.getByRole('navigation', { name: 'Alanavigaatio' });
  if (await bar.isVisible()) {
    limit = (await box(bar)).y;
  }
  expect(saveBox.y + saveBox.height, `${label} save button`).toBeLessThanOrEqual(limit);
  expect(await page.evaluate(() => window.scrollY), `${label} not scrolled`).toBe(0);
  expect(saveBox.height, `${label} save height`).toBeGreaterThanOrEqual(44);
}

test('the sidebar and the phone menu open both views and mark them active', async ({ page }) => {
  await page.setViewportSize(desktop);
  await page.goto('/etusivu');
  const sidebar = page.locator('.desktop-sidebar');
  await sidebar.getByRole('button', { name: 'Asiakkaat' }).click();
  await expect(page).toHaveURL(/\/asiakkaat$/);
  await expect(page.getByRole('heading', { name: 'Asiakkaat', level: 1 })).toBeVisible();
  await expect(sidebar.getByRole('button', { name: 'Asiakkaat' })).toHaveAttribute('aria-current', 'page');
  await sidebar.getByRole('button', { name: 'Palvelut' }).click();
  await expect(page).toHaveURL(/\/palvelut$/);
  await expect(sidebar.getByRole('button', { name: 'Palvelut' })).toHaveAttribute('aria-current', 'page');

  for (const viewport of phones) {
    await page.setViewportSize(viewport);
    await page.goto('/etusivu');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await page.getByRole('dialog', { name: 'Päävalikko' }).getByRole('button', { name: 'Asiakkaat' }).click();
    await expect(page).toHaveURL(/\/asiakkaat$/);
    await expect(clientList(page)).toBeVisible();
    // The bottom bar and the menu stay as they are.
    await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toBeVisible();
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    const menu = page.getByRole('dialog', { name: 'Päävalikko' });
    await expect(menu.getByRole('button', { name: 'Asiakkaat' })).toHaveAttribute('aria-current', 'page');
    await menu.getByRole('button', { name: 'Palvelut' }).click();
    await expect(page).toHaveURL(/\/palvelut$/);
    await expect(serviceList(page)).toBeVisible();
  }
});

test('no client or service view scrolls sideways', async ({ page }) => {
  test.setTimeout(120000);
  const urls = ['/asiakkaat', '/asiakkaat/1', '/asiakkaat/1/muokkaa', '/asiakkaat/uusi', '/palvelut', '/palvelut/1', '/palvelut/1/muokkaa', '/palvelut/uusi'];
  for (const viewport of allScreens) {
    await page.setViewportSize(viewport);
    for (const url of urls) {
      await page.goto(url);
      await expect(page.locator('.directory, .directory-list--table').first()).toBeVisible();
      expect(await horizontalOverflow(page), `${url} ${viewport.width}x${viewport.height}`).toBeLessThanOrEqual(0);
    }
  }
});

test('clients are added, searched, edited, archived and restored on desktop and phone', async ({ page }) => {
  test.setTimeout(120000);
  for (const viewport of [desktop, ...phones]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/asiakkaat');

    // Add, with validation first.
    await page.getByRole('button', { name: 'Uusi asiakas' }).click();
    await expect(page).toHaveURL(/\/asiakkaat\/uusi$/);
    const form = page.getByRole('form', { name: 'Uusi asiakas' });
    if (isPhone(viewport)) {
      await expectSaveOnFirstScreen(page, label);
    }
    await form.getByRole('button', { name: 'Tallenna' }).click();
    await expect(form.getByText('Anna etunimi.')).toBeVisible();
    await expect(form.getByLabel('Etunimi')).toBeFocused();
    await form.getByLabel('Etunimi').fill('Testi');
    await form.getByLabel('Sukunimi').fill('Uusiasiakas');
    await form.getByLabel('Puhelin').fill('040 000 0077');
    await form.getByLabel('Katuosoite').fill('Testikatu 4');
    await form.getByLabel('Postinumero').fill('00400');
    await form.getByLabel('Postitoimipaikka').fill('Esimerkkilä');
    await form.getByRole('button', { name: 'Tallenna' }).click();
    await expect(page.getByRole('heading', { name: 'Testi Uusiasiakas', level: 2 })).toBeVisible();
    await expect(page.getByRole('status')).toContainText('Asiakas tallennettu.');
    await expect(page.getByText('Testikatu 4, 00400 Esimerkkilä')).toBeVisible();

    // Search.
    if (isPhone(viewport)) {
      await page.getByRole('link', { name: 'Asiakkaat' }).click();
    }
    await page.getByLabel('Hae asiakasta').fill('testikatu');
    await expect(clientList(page).getByRole('link')).toHaveCount(1);
    await clientList(page).getByRole('link', { name: 'Testi Uusiasiakas' }).click();

    // Edit.
    await page.getByRole('button', { name: 'Muokkaa' }).click();
    const edit = page.getByRole('form', { name: 'Muokkaa asiakasta' });
    await edit.getByLabel('Sukunimi').fill('Muokattu');
    await edit.getByRole('button', { name: 'Tallenna' }).click();
    await expect(page.getByRole('heading', { name: 'Testi Muokattu', level: 2 })).toBeVisible();

    // Archive and restore.
    await page.getByRole('button', { name: 'Lisävalinnat' }).click();
    await page.getByRole('button', { name: 'Arkistoi asiakas' }).click();
    await expect(page.getByText('Arkistoitu', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Palauta aktiiviseksi' }).click();
    await expect(page.getByRole('status')).toContainText('Asiakas palautettu aktiiviseksi.');
    await expect(page.getByText('Arkistoitu', { exact: true })).toHaveCount(0);
    expect(await horizontalOverflow(page), label).toBeLessThanOrEqual(0);
  }
});

test('services are added, searched, edited, archived and restored on desktop and phone', async ({ page }) => {
  test.setTimeout(120000);
  for (const viewport of [desktop, ...phones]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/palvelut');

    await page.getByRole('button', { name: 'Uusi palvelu' }).click();
    const form = page.getByRole('form', { name: 'Uusi palvelu' });
    if (isPhone(viewport)) {
      await expectSaveOnFirstScreen(page, label);
    }
    await form.getByLabel('Hinta €/h').fill('abc');
    await form.getByRole('button', { name: 'Tallenna' }).click();
    await expect(form.getByText('Anna palvelun nimi.')).toBeVisible();
    await expect(form.getByText('Anna hinta euroina, esimerkiksi 32,50.')).toBeVisible();
    await form.getByLabel('Palvelun nimi').fill('Testauspalvelu');
    await form.getByLabel('Kuvaus').fill('Kuvaus testiä varten.');
    await form.getByLabel('Hinta €/h').fill('29,90');
    await form.getByRole('button', { name: 'Tallenna' }).click();
    await expect(page.getByRole('heading', { name: 'Testauspalvelu', level: 2 })).toBeVisible();
    await expect(page.locator('dd', { hasText: '29,90 €/h' })).toBeVisible();

    if (isPhone(viewport)) {
      await page.getByRole('link', { name: 'Palvelut' }).click();
    }
    await page.getByLabel('Hae palvelua').fill('testaus');
    await expect(serviceList(page).getByRole('link')).toHaveCount(1);
    await serviceList(page).getByRole('link', { name: /Testauspalvelu/ }).click();

    await page.getByRole('button', { name: 'Muokkaa' }).click();
    const edit = page.getByRole('form', { name: 'Muokkaa palvelua' });
    await edit.getByLabel('Hinta €/h').fill('31');
    await edit.getByRole('button', { name: 'Tallenna' }).click();
    await expect(page.locator('dd', { hasText: '31,00 €/h' })).toBeVisible();

    await page.getByRole('button', { name: 'Lisävalinnat' }).click();
    await page.getByRole('button', { name: 'Arkistoi palvelu' }).click();
    await expect(page.getByText('Arkistoitu', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Palauta aktiiviseksi' }).click();
    await expect(page.getByText('Arkistoitu', { exact: true })).toHaveCount(0);
    expect(await horizontalOverflow(page), label).toBeLessThanOrEqual(0);
  }
});

test('the visit view lists the changed clients and services and fills in the service price', async ({ page }) => {
  await page.setViewportSize(desktop);
  await page.goto('/palvelut/1');
  await page.getByRole('button', { name: 'Muokkaa' }).click();
  await page.getByRole('form', { name: 'Muokkaa palvelua' }).getByLabel('Hinta €/h').fill('34,50');
  await page.getByRole('button', { name: 'Tallenna' }).click();
  await expect(page.locator('dd', { hasText: '34,50 €/h' })).toBeVisible();

  // Archive client 2 and service 2 so that new visits no longer offer them.
  await page.getByRole('link', { name: /Asennustyö/ }).click();
  await page.getByRole('button', { name: 'Lisävalinnat' }).click();
  await page.getByRole('button', { name: 'Arkistoi palvelu' }).click();
  await expect(page.getByText('Arkistoitu', { exact: true })).toBeVisible();
  await page.locator('.desktop-sidebar').getByRole('button', { name: 'Asiakkaat' }).click();
  await clientList(page).getByRole('link', { name: 'Esimerkkiasiakas 2' }).click();
  await page.getByRole('button', { name: 'Lisävalinnat' }).click();
  await page.getByRole('button', { name: 'Arkistoi asiakas' }).click();
  await expect(page.getByText('Arkistoitu', { exact: true })).toBeVisible();

  // Inside the app, so that the in-memory preview data is kept.
  await page.locator('.desktop-sidebar').getByRole('button', { name: 'Etusivu' }).click();
  await page.getByRole('button', { name: 'Luo käynti' }).first().click();
  const client = page.getByLabel('Asiakas', { exact: true });
  const service = page.getByLabel('Palvelu', { exact: true });
  await expect(client.locator('option', { hasText: 'Esimerkkiasiakas 2' })).toHaveCount(0);
  await expect(client.locator('option', { hasText: 'Esimerkkiasiakas 1' })).toHaveCount(1);
  await expect(service.locator('option', { hasText: 'Asennustyö' })).toHaveCount(0);
  await service.selectOption('1');
  const price = page.getByLabel('Hinta €/h');
  await expect(price).toHaveValue('34,50');
  await price.fill('38,00');
  await expect(price).toHaveValue('38,00');
});

test('a client is added with the keyboard only', async ({ page }) => {
  await page.setViewportSize(desktop);
  await page.goto('/asiakkaat');
  const newButton = page.getByRole('button', { name: 'Uusi asiakas' });
  await newButton.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('form', { name: 'Uusi asiakas' })).toBeVisible();
  await page.getByLabel('Etunimi').focus();
  await page.keyboard.type('Näppäin');
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Sukunimi')).toBeFocused();
  await page.keyboard.type('Käyttäjä');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Näppäin Käyttäjä', level: 2 })).toBeVisible();

  // The list rows are links reached with Tab; the focus is visible.
  await page.getByLabel('Hae asiakasta').focus();
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Näytä')).toBeFocused();
  await page.keyboard.press('Tab');
  const firstRow = clientList(page).getByRole('link').first();
  await expect(firstRow).toBeFocused();
  const outline = await firstRow.evaluate((element) => window.getComputedStyle(element).outlineStyle);
  expect(outline).not.toBe('none');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/asiakkaat\/\d+$/);
});

test('the services table of a wide screen opens, edits, archives and restores services', async ({ page }) => {
  for (const viewport of [desktop, { width: 1920, height: 1080 }, { width: 1200, height: 800 }]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/palvelut');
    const table = page.getByRole('table', { name: 'Palvelut' });
    await expect(table, label).toBeVisible();
    await expect(table.getByRole('columnheader')).toHaveText(['Palvelu', 'Kuvaus', 'Hinta', 'Toiminnot']);
    await expect(table.getByRole('row', { name: /Asennustyö/ })).toContainText('45,50 €/h');
    expect(await horizontalOverflow(page), label).toBeLessThanOrEqual(0);

    // Archive and restore from the row's additional options, without leaving the table.
    await table.getByRole('button', { name: 'Lisävalinnat: Konsultointi' }).click();
    await page.getByRole('button', { name: 'Arkistoi palvelu' }).click();
    await expect(page.getByRole('status')).toContainText('Palvelu arkistoitu.');
    await expect(table.getByRole('row', { name: /Konsultointi/ })).toHaveCount(0);
    await page.getByLabel('Näytä').selectOption('archived');
    await page.getByRole('button', { name: 'Palauta aktiiviseksi' }).click();
    await expect(page.getByRole('status')).toContainText('Palvelu palautettu aktiiviseksi.');
    await page.getByLabel('Näytä').selectOption('active');
    await expect(table.getByRole('row', { name: /Konsultointi/ })).toHaveCount(1);
    await expect(page).toHaveURL(/\/palvelut$/);

    // The edit button opens the form; a row opens the service.
    await table.getByRole('button', { name: 'Muokkaa: Asiakaskäynti' }).click();
    await expect(page).toHaveURL(/\/palvelut\/1\/muokkaa$/);
    await page.getByRole('button', { name: 'Peruuta' }).click();
    await page.locator('.desktop-sidebar').getByRole('button', { name: 'Palvelut' }).click();
    await table.getByRole('row', { name: /Asennustyö/ }).getByText('Laitteiden ja tarvikkeiden asennus.').click();
    await expect(page).toHaveURL(/\/palvelut\/2$/);
    await expect(page.getByRole('heading', { name: 'Asennustyö', level: 2 })).toBeVisible();
  }

  // Below 1200 px the list beside the details stays.
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.goto('/palvelut');
  await expect(serviceList(page)).toBeVisible();
  await expect(page.getByRole('table')).toHaveCount(0);
});

test('the client details have keyboard-operable tabs of the shared size', async ({ page }) => {
  for (const viewport of [desktop, ...phones]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/asiakkaat/1');
    const basic = page.getByRole('tab', { name: 'Perustiedot' });
    const settings = page.getByRole('tab', { name: 'Palveluasetukset' });
    await expect(basic).toHaveAttribute('aria-selected', 'true');
    for (const tab of [basic, settings]) {
      const size = await box(tab);
      expect(size.height, `${label} tab height`).toBeGreaterThanOrEqual(48);
      await expect(tab, label).toBeInViewport({ ratio: 1 });
    }
    await basic.focus();
    await page.keyboard.press('ArrowRight');
    await expect(settings).toBeFocused();
    await expect(settings).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('region', { name: 'Tallennetut reitit' })).toBeVisible();
    await page.keyboard.press('Home');
    await expect(basic).toBeFocused();
    await expect(page.getByRole('region', { name: 'Asiakkaan tiedot' })).toBeVisible();
    expect(await horizontalOverflow(page), label).toBeLessThanOrEqual(0);
  }
});

test('the phone link is a full touch target and the save labels stay on one readable line', async ({ page }) => {
  const screens = [desktop, { width: 430, height: 932 }, { width: 375, height: 667 }, ...phones, { width: 320, height: 568 }];
  for (const viewport of screens) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/asiakkaat/1');
    const phone = page.getByRole('link', { name: '040 000 0001' });
    const phoneBox = await box(phone);
    expect(phoneBox.height, `${label} phone link height`).toBeGreaterThanOrEqual(44);
    expect(phoneBox.width, `${label} phone link width`).toBeGreaterThanOrEqual(44);
    for (const url of ['/asiakkaat/1/muokkaa', '/palvelut/1/muokkaa', '/asiakkaat/uusi', '/palvelut/uusi']) {
      await page.goto(url);
      for (const name of ['Peruuta', 'Tallenna muutokset', 'Tallenna']) {
        const button = page.getByRole('button', { name, exact: true });
        if ((await button.count()) === 0) {
          continue;
        }
        const metrics = await button.evaluate((element) => {
          const style = getComputedStyle(element);
          const text = element.querySelector('span') ?? element;
          return {
            fontSize: parseFloat(style.fontSize),
            lineHeight: parseFloat(style.lineHeight),
            textHeight: text.getBoundingClientRect().height,
            clipped: element.scrollWidth > element.clientWidth,
          };
        });
        expect(metrics.fontSize, `${label} ${url} ${name} font`).toBeGreaterThanOrEqual(18);
        expect(metrics.textHeight, `${label} ${url} ${name} one line`).toBeLessThan(metrics.lineHeight * 1.5);
        expect(metrics.clipped, `${label} ${url} ${name} not clipped`).toBe(false);
      }
      expect(await horizontalOverflow(page), `${label} ${url}`).toBeLessThanOrEqual(0);
    }
  }
});

test('capture GUI-05/06 screenshots', async ({ page }) => {
  test.setTimeout(180000);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui0506');

  async function capture(name: string) {
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled' });
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });
  const screens = [desktop, { width: 1920, height: 1080 }, ...phones];
  for (const viewport of screens) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    for (const view of [
      { name: 'clients', base: '/asiakkaat' },
      { name: 'services', base: '/palvelut' },
    ]) {
      await page.goto(view.base);
      await expect(page.locator('.directory, .directory-list--table').first()).toBeVisible();
      await capture(`${view.name}-list-${size}`);
      await page.goto(`${view.base}/1`);
      await expect(page.getByRole('heading', { level: 2 })).toBeVisible();
      await capture(`${view.name}-detail-${size}`);
      if (view.name === 'clients') {
        await page.getByRole('tab', { name: 'Palveluasetukset' }).click();
        await capture(`${view.name}-detail-services-tab-${size}`);
      }
      await page.goto(`${view.base}/1/muokkaa`);
      await expect(page.getByRole('form')).toBeVisible();
      await capture(`${view.name}-edit-${size}`);
      await page.goto(`${view.base}/uusi`);
      await expect(page.getByRole('form')).toBeVisible();
      await capture(`${view.name}-new-${size}`);
    }
  }
});
