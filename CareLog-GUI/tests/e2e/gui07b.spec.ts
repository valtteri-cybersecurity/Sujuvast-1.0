import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-07B Reitit: client routes, own routes and errand places on the shared preview data.
test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

// 12:30 on Tuesday 8 December 2026 in Helsinki, as in the other views of the preview data.
const NOW = new Date('2026-12-08T10:30:00Z');
const desktop = { width: 1440, height: 900 };
const phone = { width: 390, height: 844 };
const phoneWidths = [320, 360, 390, 430];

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

async function openRoutes(page: Page, address = '/reitit') {
  await page.clock.setFixedTime(NOW);
  await page.goto(address);
  await expect(page.getByRole('heading', { level: 1, name: 'Reitit' })).toBeAttached();
  await expect(page.getByText('Ladataan tietoja…')).toHaveCount(0);
}

function sidebar(page: Page) {
  return page.getByLabel('Päänavigaatio');
}

function tab(page: Page, name: string) {
  return page.getByRole('tablist', { name: 'Reittien välilehdet' }).getByRole('tab', { name });
}

function routeForm(page: Page, name = 'Uusi reitti') {
  return page.getByRole('form', { name });
}

async function choose(scope: Page | Locator, label: string, text: string, option: string) {
  const field = scope.getByRole('combobox', { name: label, exact: true });
  await field.click();
  await field.fill(text);
  await scope.getByRole('listbox', { name: label, exact: true }).getByRole('option', { name: option, exact: true }).click();
}

// Monday 7 December is in the week shown first.
async function currentWeek(page: Page) {
  await expect(page.getByRole('heading', { level: 1, name: 'Käynnit' })).toBeAttached();
  await expect(page.getByText('Ladataan käyntejä…')).toHaveCount(0);
  await expect(page.locator('.calendar-nav__title')).toHaveText('vko 50 (7.–13.12.2026)');
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

async function smallestHeight(locator: Locator): Promise<number> {
  const heights = await locator.evaluateAll((elements) => {
    const found: number[] = [];
    for (const element of elements) {
      found.push(element.getBoundingClientRect().height);
    }
    return found;
  });
  expect(heights.length).toBeGreaterThan(0);
  let smallest = heights[0];
  for (const height of heights) {
    if (height < smallest) {
      smallest = height;
    }
  }
  return smallest;
}

test('Reitit has three tabs with their own add buttons, searches and records beside the list', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page);

  await expect(sidebar(page).getByRole('button', { name: 'Reitit' })).toHaveAttribute('aria-current', 'page');
  await expect(tab(page, 'Asiakasreitit')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('button', { name: 'Uusi asiakasreitti' })).toBeVisible();
  const clients = page.getByRole('navigation', { name: 'Asiakkaat ja reitit' });
  await expect(clients.getByRole('link')).toHaveCount(6);
  await expect(clients.getByRole('link', { name: /Hilma Esimerkki/ })).toContainText('4 reittiä');
  // The first client is open beside the list.
  await expect(clients.getByRole('link').first()).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { level: 2, name: 'Aino Esimerkki' })).toBeVisible();
  // No map, banner or status badge.
  await expect(page.locator('iframe, canvas, .status-banner')).toHaveCount(0);

  // Search finds a client by a route name.
  await page.getByLabel('Hae asiakasta tai reittiä').fill('apteekki');
  await expect(clients.getByRole('link')).toHaveCount(2);
  await page.getByLabel('Hae asiakasta tai reittiä').fill('');

  await clients.getByRole('link', { name: /Hilma Esimerkki/ }).click();
  await expect(page).toHaveURL(/\/reitit\/asiakas\/6$/);
  const table = page.getByRole('table', { name: 'Asiakkaan reitit' });
  await expect(table.getByRole('columnheader')).toHaveText(['Reitin nimi', 'Kulku', 'Kohteita', 'Pituus', 'Toiminnot']);
  await expect(table.getByRole('row')).toHaveCount(5);
  await expect(table.getByRole('row').nth(1)).toContainText('Kotikäynti');
  await expect(table.getByRole('button', { name: 'Poista: Kotikäynti' })).toHaveCount(0);
  await expect(table.getByRole('button', { name: 'Poista: Hilman lähikauppa' })).toBeVisible();
  // The table fits in its card: the last action is not cut off.
  const card = await page.locator('.directory__detail').boundingBox();
  const lastAction = await table.getByRole('button', { name: 'Poista: Hilman pankkiasiointi' }).boundingBox();
  expect(card && lastAction && lastAction.x + lastAction.width <= card.x + card.width).toBe(true);

  await table.getByRole('row', { name: /Hilman pankkiasiointi/ }).click();
  await expect(page).toHaveURL(/\/reitit\/reitti\/client-8$/);
  const chosen = page.getByRole('region', { name: 'Hilman pankkiasiointi' });
  await expect(chosen).toContainText('Koti (lähtö)');
  await expect(chosen).toContainText('Hilman pankki');
  await expect(chosen).toContainText('Koti (paluu)');
  await expect(chosen).toContainText('Yhteensä 12 km');
  await expect(chosen.getByText('esimerkkietäisyys')).toBeVisible();

  await tab(page, 'Omat reitit').click();
  await expect(page).toHaveURL(/\/reitit\/omat$/);
  await expect(page.getByRole('button', { name: 'Uusi oma reitti' })).toBeVisible();
  const own = page.getByRole('navigation', { name: 'Omat reitit' });
  for (const name of ['Koti–Pankki', 'Koti–Toimisto', 'Tarvikkeiden hankinta', 'Koti–Posti']) {
    await expect(own.getByRole('link', { name: new RegExp(name) })).toBeVisible();
  }
  await expect(page.locator('.directory__detail').getByRole('heading', { level: 2 })).toBeVisible();
  await page.getByLabel('Hae omista reiteistä').fill('tarvik');
  await expect(own.getByRole('link')).toHaveCount(1);
  await own.getByRole('link', { name: /Tarvikkeiden hankinta/ }).click();
  const supplies = page.getByRole('article', { name: 'Tarvikkeiden hankinta' });
  await expect(supplies.getByRole('heading', { name: 'Perustiedot' })).toBeVisible();
  await expect(supplies.getByRole('heading', { name: 'Reitin kohteet (järjestyksessä)' })).toBeVisible();
  await expect(supplies).toContainText('Tarvikeliike');

  await tab(page, 'Asiointikohteet').click();
  await expect(page).toHaveURL(/\/reitit\/kohteet$/);
  await expect(page.getByRole('button', { name: 'Uusi asiointikohde' })).toBeVisible();
  const places = page.getByRole('navigation', { name: 'Asiointikohteet' });
  await expect(places.getByRole('link', { name: /Hilman apteekki/ })).toContainText('Hilma Esimerkki');
  await page.getByLabel('Hae asiointikohdetta').fill('toimistotie');
  await expect(places.getByRole('link')).toHaveCount(1);
  await places.getByRole('link', { name: /Toimisto/ }).click();
  const office = page.getByRole('article', { name: 'Toimisto' });
  await expect(office).toContainText('Yleinen kohde');
  await expect(office.getByRole('link', { name: 'Koti–Toimisto' })).toBeVisible();
  expect(problems).toEqual([]);
});

test('a client route is added with a reordered stop and typed kilometres, then edited, copied and deleted', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/asiakas/3');
  await page.getByRole('button', { name: 'Uusi asiakasreitti' }).click();
  await expect(page).toHaveURL(/\/reitit\/uusi\?tyyppi=asiakas&asiakas=3$/);
  const form = routeForm(page);
  await expect(form.getByRole('combobox', { name: 'Asiakas' })).toHaveValue('Esimerkkiasiakas 3');
  await expect(form.getByRole('checkbox', { name: 'Sisällytä paluumatka' })).toBeChecked();

  await form.getByRole('button', { name: 'Tallenna reitti' }).click();
  await expect(form.getByText('Anna reitille nimi.')).toBeVisible();
  await expect(form.getByLabel('Reitin nimi')).toBeFocused();
  await form.getByLabel('Reitin nimi').fill('Pankin ja postin kautta');

  // Two stops, then the second is moved up with the keyboard.
  await form.getByRole('button', { name: 'Lisää välikohde' }).click();
  await expect(form.getByRole('combobox', { name: 'Välikohde 1' })).toBeFocused();
  await choose(form, 'Välikohde 1', 'pank', 'Pankki, Esimerkkipankki');
  await form.getByRole('button', { name: 'Lisää välikohde' }).click();
  await choose(form, 'Välikohde 2', 'post', 'Posti, Esimerkkiposti');
  await form.getByRole('button', { name: 'Siirrä välikohde 2 ylös' }).focus();
  await page.keyboard.press('Enter');
  await expect(form.getByRole('combobox', { name: 'Välikohde 1' })).toHaveValue('Posti');
  await expect(form.getByRole('combobox', { name: 'Välikohde 2' })).toHaveValue('Pankki');
  await expect(form.getByRole('button', { name: 'Siirrä välikohde 1 ylös' })).toBeDisabled();

  // Every leg gets an example distance, which can be typed over; the way back is its own leg.
  const legs = form.getByRole('list', { name: 'Matkaosuudet' });
  await expect(legs.getByRole('listitem')).toHaveCount(4);
  const typed = [
    { label: 'Osuus 1: Koti – Posti, kilometrit', km: '4,0' },
    { label: 'Osuus 2: Posti – Pankki, kilometrit', km: '1,2' },
    { label: 'Osuus 3: Pankki – Esimerkkiasiakas 3, kilometrit', km: '2,3' },
    { label: 'Osuus 4: Esimerkkiasiakas 3 – Koti, kilometrit', km: '7,5' },
  ];
  for (const leg of typed) {
    await expect(form.getByLabel(leg.label)).not.toHaveValue('');
  }
  const total = form.locator('.routes-stops__total');
  for (const leg of typed) {
    await form.getByLabel(leg.label).fill(leg.km);
  }
  await expect(total).toHaveText('Yhteensä 15 km');
  await form.getByLabel('Osuus 3: Pankki – Esimerkkiasiakas 3, kilometrit').fill('3,3');
  await expect(total).toHaveText('Yhteensä 16 km');
  await form.getByRole('button', { name: 'Tallenna reitti' }).click();

  await expect(page.getByRole('status').first()).toContainText('Reitti tallennettu.');
  const saved = page.getByRole('region', { name: 'Pankin ja postin kautta' });
  await expect(saved).toContainText('Posti');
  await expect(saved).toContainText('7,5 km');
  const newId = page.url().split('/').pop() ?? '';

  // Edit: the type is fixed and the changed name is saved.
  await saved.getByRole('button', { name: 'Muokkaa' }).click();
  const edit = routeForm(page, 'Muokkaa reittiä');
  await expect(edit.getByRole('button', { name: 'Oma reitti' })).toBeDisabled();
  await expect(edit.getByLabel('Osuus 4: Esimerkkiasiakas 3 – Koti, kilometrit')).toHaveValue('7,50');
  await edit.getByRole('button', { name: 'Poista välikohde 2' }).click();
  await edit.getByLabel('Reitin nimi').fill('Postin kautta');
  await edit.getByRole('button', { name: 'Tallenna reitti' }).click();
  const edited = page.getByRole('region', { name: 'Postin kautta' });
  await expect(edited).not.toContainText('Pankki');
  await expect(page).toHaveURL(new RegExp(`/reitit/reitti/${newId}$`));

  // The visit view offers the new route at once, without a reload.
  await sidebar(page).getByRole('button', { name: 'Etusivu' }).click();
  await sidebar(page).getByRole('button', { name: 'Luo käynti' }).click();
  await page.locator('.visit-modes').getByRole('button', { name: 'Laajanäkymä' }).click();
  const plan = page.getByRole('form', { name: 'Laajanäkymä' });
  await plan.getByLabel('Asiakas', { exact: true }).selectOption('3');
  const menu = plan.getByLabel('Reitti', { exact: true });
  await expect(menu.locator('option', { hasText: 'Postin kautta' })).toHaveCount(1);
  // Kotikäynti stays the default route and Kirjaa matka stays on.
  await expect(menu.locator('option:checked')).toHaveText('Kotikäynti');
  await expect(plan.getByLabel('Kirjaa matka')).toBeChecked();

  // Copy and delete on the register.
  await sidebar(page).getByRole('button', { name: 'Reitit' }).click();
  await page.getByRole('navigation', { name: 'Asiakkaat ja reitit' }).getByRole('link', { name: /Esimerkkiasiakas 3/ }).click();
  const table = page.getByRole('table', { name: 'Asiakkaan reitit' });
  await table.getByRole('button', { name: 'Kopioi: Postin kautta' }).click();
  const copy = routeForm(page, 'Muokkaa reittiä');
  await expect(copy.getByLabel('Reitin nimi')).toHaveValue('Kopio – Postin kautta');
  await copy.getByRole('button', { name: 'Tallenna reitti' }).click();
  await expect(page.getByRole('region', { name: 'Kopio – Postin kautta' })).toBeVisible();

  const remove = table.getByRole('button', { name: 'Poista: Kopio – Postin kautta' });
  await remove.click();
  const dialog = page.getByRole('alertdialog', { name: 'Poistetaanko reitti?' });
  await expect(dialog).toContainText('Aiemmin kirjatut matkat eivät muutu.');
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(remove).toBeFocused();
  await remove.click();
  await dialog.getByRole('button', { name: 'Poista reitti' }).click();
  await expect(page.getByRole('status').first()).toContainText('Reitti poistettu.');
  await expect(table.getByRole('row', { name: /Kopio – Postin kautta/ })).toHaveCount(0);
  await expect(table.getByRole('row', { name: /Postin kautta/ })).toHaveCount(1);
  expect(problems).toEqual([]);
});

test('the home visit is always first, cannot be deleted and only its kilometres change', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/asiakas/1');
  const table = page.getByRole('table', { name: 'Asiakkaan reitit' });
  await expect(table.getByRole('row').nth(1)).toContainText('Kotikäynti');
  const home = page.getByRole('region', { name: 'Kotikäynti' });
  await expect(home.getByRole('button', { name: 'Poista' })).toHaveCount(0);
  await home.getByRole('button', { name: 'Muokkaa' }).click();
  const form = routeForm(page, 'Muokkaa reittiä');
  await expect(form.getByLabel('Reitin nimi')).toHaveCount(0);
  await expect(form.getByRole('combobox')).toHaveCount(0);
  await expect(form.getByRole('button', { name: 'Lisää välikohde' })).toHaveCount(0);
  await form.getByLabel('Osuus 1: Koti – Esimerkkiasiakas 1, kilometrit').fill('6,5');
  await form.getByRole('button', { name: 'Tallenna reitti' }).click();
  await expect(page.getByRole('status').first()).toContainText('Reitti tallennettu.');
  await expect(page.getByRole('region', { name: 'Kotikäynti' })).toContainText('6,5 km');
  await expect(table.getByRole('row').nth(1)).toContainText('Kotikäynti');
  expect(problems).toEqual([]);
});

test('an own route is added from places and offered in Merkitse toteutuneeksi', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/omat');
  await page.getByRole('button', { name: 'Uusi oma reitti' }).click();
  const form = routeForm(page);
  await expect(form.getByRole('button', { name: 'Oma reitti' })).toHaveAttribute('aria-pressed', 'true');
  await expect(form.getByRole('combobox', { name: 'Asiakas' })).toHaveCount(0);
  await form.getByLabel('Reitin nimi').fill('Koti–Rautakauppa');
  await choose(form, 'Määränpää', 'rauta', 'Tarvikeliike, Esimerkkirauta');
  await expect(form.getByLabel('Osuus 1: Koti – Tarvikeliike, kilometrit')).not.toHaveValue('');
  await form.getByRole('checkbox', { name: 'Sisällytä paluumatka' }).uncheck();
  await expect(form.getByRole('list', { name: 'Matkaosuudet' }).getByRole('listitem')).toHaveCount(1);
  await form.getByRole('button', { name: 'Tallenna reitti' }).click();
  const saved = page.getByRole('article', { name: 'Koti–Rautakauppa' });
  await expect(saved).toContainText('Tarvikeliike');
  await expect(page.getByRole('navigation', { name: 'Omat reitit' }).getByRole('link', { name: /Koti–Rautakauppa/ })).toHaveAttribute(
    'aria-current',
    'page',
  );

  await sidebar(page).getByRole('button', { name: 'Etusivu' }).click();
  await sidebar(page).getByRole('button', { name: 'Luo käynti' }).click();
  await page.locator('.visit-modes').getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  const completion = page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
  await completion.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
  const menu = completion.getByLabel('Reitti', { exact: true });
  await expect(menu.locator('optgroup[label="Omat reitit"] option', { hasText: 'Koti–Rautakauppa' })).toHaveCount(1);
  expect(problems).toEqual([]);
});

test('a place is found by the example search, linked to a client and deleted with its routes named', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/kohteet');
  await page.getByRole('button', { name: 'Uusi asiointikohde' }).click();
  const form = page.getByRole('form', { name: 'Uusi asiointikohde' });
  await form.getByRole('button', { name: 'Tallenna kohde' }).click();
  await expect(form.getByText('Anna kohteelle oma nimi.')).toBeVisible();

  await form.getByRole('button', { name: 'Hae kohde' }).click();
  await form.getByLabel('Asiointikohde').fill('kirjasto');
  await form.getByLabel('Asiointikohde').press('Enter');
  const result = form.getByRole('button', { name: /Esimerkkikirjasto/ });
  await expect(result).toContainText('Esimerkkihakutulos');
  await result.click();
  await form.getByLabel('Oma nimi kohteelle').fill('Penan kirjasto');
  await form.getByRole('button', { name: 'Käytä kohdetta' }).click();
  await expect(form.getByLabel('Oma nimi', { exact: true })).toHaveValue('Penan kirjasto');
  await expect(form.getByLabel('Virallinen nimi')).toHaveValue('Esimerkkikirjasto');
  await choose(form, 'Asiakas', 'pena', 'Pena Esimerkki');
  await form.getByRole('button', { name: 'Tallenna kohde' }).click();

  const place = page.getByRole('article', { name: 'Penan kirjasto' });
  await expect(place).toContainText('Esimerkkikirjasto');
  await expect(place.getByRole('link', { name: 'Pena Esimerkki' })).toHaveAttribute('href', '/asiakkaat/5');
  const list = page.getByRole('navigation', { name: 'Asiointikohteet' });
  await expect(list.getByRole('link', { name: /Penan kirjasto/ })).toContainText('Pena Esimerkki');

  // Edit keeps the alias unique.
  await place.getByRole('button', { name: 'Muokkaa' }).click();
  const edit = page.getByRole('form', { name: 'Muokkaa kohdetta' });
  await edit.getByLabel('Oma nimi', { exact: true }).fill('Posti');
  await edit.getByRole('button', { name: 'Tallenna kohde' }).click();
  await expect(edit.getByText('Tällä nimellä on jo kohde. Anna toinen nimi.')).toBeVisible();
  await edit.getByLabel('Oma nimi', { exact: true }).fill('Kirjasto');
  await edit.getByRole('button', { name: 'Tallenna kohde' }).click();
  await expect(page.getByRole('article', { name: 'Kirjasto' })).toBeVisible();

  // The new place is a choice of a route.
  await tab(page, 'Omat reitit').click();
  await page.getByRole('button', { name: 'Uusi oma reitti' }).click();
  await choose(routeForm(page), 'Määränpää', 'kirja', 'Kirjasto, Esimerkkikirjasto');
  await routeForm(page).getByRole('button', { name: 'Peruuta' }).click();

  // A place used by routes names them before it is deleted; the routes keep their legs.
  await tab(page, 'Asiointikohteet').click();
  await list.getByRole('link', { name: /^Pankki/ }).click();
  const bank = page.getByRole('article', { name: 'Pankki' });
  await bank.getByRole('button', { name: 'Poista' }).click();
  const dialog = page.getByRole('alertdialog', { name: 'Poistetaanko kohde?' });
  await expect(dialog).toContainText('Reitit säilyttävät tallennetut osuutensa.');
  await expect(dialog.getByRole('listitem')).toHaveText(['Koti–Pankki']);
  await dialog.getByRole('button', { name: 'Poista kohde' }).click();
  await expect(page.getByRole('status').first()).toContainText('Kohde poistettu.');
  await expect(list.getByRole('link', { name: /^Pankki/ })).toHaveCount(0);
  await tab(page, 'Omat reitit').click();
  await page.getByRole('navigation', { name: 'Omat reitit' }).getByRole('link', { name: /Koti–Pankki/ }).click();
  await expect(page.getByRole('article', { name: 'Koti–Pankki' })).toContainText('Pankki');
  expect(problems).toEqual([]);
});

test('a completed visit keeps its trip when the route of the plan is edited and deleted', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await page.clock.setFixedTime(NOW);
  await page.goto('/kaynnit');
  await currentWeek(page);
  const yesterday = 'Esimerkkiasiakas 1, Asiakaskäynti, Ma 7.12.2026, 14:00 – 15:00';
  await page.getByRole('article', { name: yesterday, exact: true }).locator('.calendar-visit__main').click();
  await page.getByRole('dialog', { name: 'Käynnin tiedot' }).getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  const completion = page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
  await expect(completion.getByLabel('Kirjaa matka')).toBeChecked();
  await expect(completion.getByLabel('Kirjaa matka')).toHaveAccessibleDescription('17,1 km');
  await completion.getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  await expect(page).toHaveURL(/\/kaynnit/);

  await sidebar(page).getByRole('button', { name: 'Reitit' }).click();
  await page.getByRole('navigation', { name: 'Asiakkaat ja reitit' }).getByRole('link', { name: /Esimerkkiasiakas 1/ }).click();
  const table = page.getByRole('table', { name: 'Asiakkaan reitit' });
  await table.getByRole('button', { name: 'Muokkaa: Hilman apteekkikäynti' }).click();
  const edit = routeForm(page, 'Muokkaa reittiä');
  await edit.getByLabel('Osuus 2: Esimerkkiasiakas 1 – Hilman apteekki, kilometrit').fill('30');
  await edit.getByRole('button', { name: 'Tallenna reitti' }).click();
  await expect(page.getByRole('region', { name: 'Hilman apteekkikäynti' })).toContainText('30 km');
  await table.getByRole('button', { name: 'Poista: Hilman apteekkikäynti' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Poista reitti' }).click();
  await expect(table.getByRole('row', { name: /Hilman apteekkikäynti/ })).toHaveCount(0);

  await sidebar(page).getByRole('button', { name: 'Käynnit' }).click();
  await currentWeek(page);
  await page.getByRole('article', { name: yesterday, exact: true }).locator('.calendar-visit__main').click();
  const details = page.getByRole('dialog', { name: 'Käynnin tiedot' });
  await expect(details).toContainText('Toteutunut');
  await expect(details).toContainText('Kilometrit17,1 km');
  expect(problems).toEqual([]);
});

test('an open place form and route form keep their values across width changes, slow rendering and full-page captures', async ({
  page,
}) => {
  test.setTimeout(180000);
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/kohteet/uusi');
  const placeForm = page.getByRole('form', { name: 'Uusi asiointikohde' });
  await expect(placeForm).toBeVisible();
  // A slow device: the rendering of a width change can fall between the steps of the user.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
  await placeForm.getByLabel('Oma nimi', { exact: true }).fill('Säilyvä kohde');
  await placeForm.getByRole('combobox', { name: 'Asiakas', exact: true }).click();
  await placeForm.getByRole('combobox', { name: 'Asiakas', exact: true }).fill('hilma');
  await placeForm.getByRole('listbox', { name: 'Asiakas', exact: true }).getByRole('option', { name: 'Hilma Esimerkki' }).click();
  await placeForm.getByLabel('Osoite').fill('Säilyväkatu 1');

  for (let round = 0; round < 3; round += 1) {
    // A turned tablet, a resized window or browser zoom crosses the compact limit both ways.
    for (const width of [800, desktop.width, phone.width, desktop.width]) {
      await page.setViewportSize({ width, height: desktop.height });
      await expect(placeForm.getByLabel('Oma nimi', { exact: true })).toHaveValue('Säilyvä kohde');
    }
    await page.screenshot({ fullPage: true });
  }
  await expect(placeForm.getByLabel('Osoite')).toHaveValue('Säilyväkatu 1');
  await expect(placeForm.getByRole('combobox', { name: 'Asiakas', exact: true })).toHaveValue('Hilma Esimerkki');
  await placeForm.getByRole('button', { name: 'Tallenna kohde' }).click();
  const place = page.getByRole('article', { name: 'Säilyvä kohde' });
  await expect(place).toContainText('Säilyväkatu 1');
  await expect(place.getByRole('link', { name: 'Hilma Esimerkki' })).toHaveAttribute('href', '/asiakkaat/6');

  await page.goto('/reitit/uusi?tyyppi=oma');
  const form = routeForm(page);
  await form.getByLabel('Reitin nimi').fill('Säilyvä reitti');
  await form.getByRole('button', { name: 'Lisää välikohde' }).click();
  for (const width of [800, desktop.width, phone.width, desktop.width]) {
    await page.setViewportSize({ width, height: desktop.height });
    await page.screenshot({ fullPage: true });
    await expect(form.getByLabel('Reitin nimi')).toHaveValue('Säilyvä reitti');
    await expect(form.getByRole('combobox', { name: 'Välikohde 1' })).toBeVisible();
  }
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
  expect(problems).toEqual([]);
});

test('long names, places and descriptions wrap, and the route actions stay in view at every width', async ({ page }) => {
  test.setTimeout(180000);
  const problems = watchErrors(page);
  const longWord = `Pitkänimisenkauppakeskuksenpysäköintihallinkautta${'x'.repeat(40)}`;
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/kohteet/uusi');
  const placeForm = page.getByRole('form', { name: 'Uusi asiointikohde' });
  await placeForm.getByLabel('Oma nimi', { exact: true }).fill(longWord);
  await placeForm.getByLabel('Osoite').fill(`Pitkä katuosoite 123 A 45, ${'Esimerkkikaupunginosa '.repeat(4)}00100 Esimerkkilä`);
  await placeForm.getByRole('button', { name: 'Tallenna kohde' }).click();
  await expect(page.getByRole('article', { name: longWord })).toBeVisible();

  await tab(page, 'Asiakasreitit').click();
  await page.getByRole('navigation', { name: 'Asiakkaat ja reitit' }).getByRole('link', { name: /Hilma Esimerkki/ }).click();
  await page.getByRole('button', { name: 'Uusi asiakasreitti' }).click();
  const form = routeForm(page);
  const routeName = `Koti – ${'Hyvin pitkä reitin nimi joka jatkuu '.repeat(3)}${longWord}`;
  await form.getByLabel('Reitin nimi').fill(routeName);
  await form.getByLabel('Kuvaus').fill(`${longWord} ${'pitkä kuvaus '.repeat(20)}`);
  await form.getByRole('button', { name: 'Lisää välikohde' }).click();
  const stop = form.getByRole('combobox', { name: 'Välikohde 1', exact: true });
  await stop.click();
  await stop.fill('Pitkänimisen');
  await form.getByRole('listbox', { name: 'Välikohde 1', exact: true }).getByRole('option', { name: new RegExp(`^${longWord}`) }).click();
  await form.getByRole('button', { name: 'Tallenna reitti' }).click();
  await expect(page.getByRole('region', { name: routeName })).toBeVisible();

  for (const width of [1366, 1400, 1440, 1920]) {
    await page.setViewportSize({ width, height: desktop.height });
    await sidebar(page).getByRole('button', { name: 'Reitit', exact: true }).click();
    await page.getByRole('navigation', { name: 'Asiakkaat ja reitit' }).getByRole('link', { name: /Hilma Esimerkki/ }).click();
    const table = page.getByRole('table', { name: 'Asiakkaan reitit' });
    if (width < 1400) {
      // The panel has no room for the table, so the routes are cards.
      await expect(table).toHaveCount(0);
      await expect(page.getByRole('link', { name: new RegExp(`^Koti – Hyvin pitkä`) })).toBeVisible();
    } else {
      await expect(table).toBeVisible();
      const fit = await page.locator('.directory-table__scroll').evaluate((element) => element.scrollWidth - element.clientWidth);
      expect(fit, `table overflow at ${width}`).toBeLessThanOrEqual(0);
      const panel = await page.locator('.directory-table__scroll').boundingBox();
      const remove = page.getByRole('button', { name: `Poista: ${routeName}` });
      const button = await remove.boundingBox();
      expect(button && panel && button.x + button.width <= panel.x + panel.width + 1, `actions in view at ${width}`).toBe(true);
    }
  }
  // On a phone the long route and the long place wrap without a sideways scroll.
  const routeAddress = await page.getByRole('link', { name: new RegExp(`^Koti – Hyvin pitkä`) }).first().getAttribute('href');
  const placeAddress = '/reitit/kohteet';
  for (const width of phoneWidths) {
    await page.setViewportSize({ width, height: phone.height });
    for (const address of [routeAddress, placeAddress]) {
      // Moving inside the app keeps the routes added in this test.
      await page.evaluate((to) => {
        window.history.pushState({}, '', to);
        window.dispatchEvent(new PopStateEvent('popstate'));
      }, address);
      await expect(page.getByText('Ladataan tietoja…')).toHaveCount(0);
      expect(await horizontalOverflow(page), `overflow at ${width} on ${address}`).toBe(0);
    }
  }
  expect(problems).toEqual([]);
});

test('a phone shows the list, then one record or form with a way back, without overflow', async ({ page }) => {
  test.setTimeout(180000);
  const problems = watchErrors(page);
  await page.setViewportSize(phone);
  await openRoutes(page);
  const clients = page.getByRole('navigation', { name: 'Asiakkaat ja reitit' });
  expect(await smallestHeight(clients.getByRole('link'))).toBeGreaterThanOrEqual(48);
  await clients.getByRole('link', { name: /Hilma Esimerkki/ }).click();
  await expect(clients).toHaveCount(0);
  await expect(page.getByRole('table')).toHaveCount(0);
  const rows = page.getByRole('navigation', { name: 'Asiakkaan reitit' });
  expect(await smallestHeight(rows.getByRole('link'))).toBeGreaterThanOrEqual(48);
  await rows.getByRole('link', { name: /Hilman lähikauppa/ }).click();
  await expect(page.getByRole('heading', { level: 2, name: 'Hilman lähikauppa' })).toBeVisible();
  await page.getByRole('link', { name: 'Hilma Esimerkki' }).click();
  await page.getByRole('link', { name: 'Asiakasreitit' }).click();
  await expect(clients).toBeVisible();

  await page.goto('/reitit/reitti/client-6/muokkaa');
  const form = routeForm(page, 'Muokkaa reittiä');
  expect(await smallestHeight(form.locator('.routes-icon-button'))).toBeGreaterThanOrEqual(44);
  await form.getByRole('link', { name: 'Takaisin' }).click();
  await expect(page).toHaveURL(/\/reitit\/reitti\/client-6$/);

  const addresses = [
    '/reitit',
    '/reitit/omat',
    '/reitit/kohteet',
    '/reitit/asiakas/6',
    '/reitit/reitti/client-7',
    '/reitit/reitti/own-5',
    '/reitit/kohteet/saved-1',
    '/reitit/uusi?tyyppi=asiakas&asiakas=6',
    '/reitit/reitti/client-6/muokkaa',
    '/reitit/kohteet/uusi',
  ];
  for (const width of phoneWidths) {
    await page.setViewportSize({ width, height: 800 });
    for (const address of addresses) {
      await openRoutes(page, address);
      expect(await horizontalOverflow(page), `${address} at ${width}`).toBeLessThanOrEqual(0);
    }
  }
  expect(problems).toEqual([]);
});

test('a double click saves, copies and deletes once on a slow device, and a double tap stays in Reitit', async ({ page }) => {
  const problems = watchErrors(page);
  for (const size of [desktop, phone]) {
    await page.setViewportSize(size);
    await openRoutes(page, '/reitit/uusi?tyyppi=asiakas&asiakas=6');
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
    const form = routeForm(page);
    await form.getByLabel('Reitin nimi').fill('Tuplaklikkaus');
    await form.getByRole('button', { name: 'Tallenna reitti' }).dblclick();
    await expect(page).toHaveURL(/\/reitit\/reitti\/client-101$/);
    // The saved route is a part of its client beside the list, or its own record on a phone.
    await expect(page.getByRole('heading', { name: 'Tuplaklikkaus', exact: true })).toBeFocused();

    await page.getByRole('button', { name: 'Kopioi', exact: true }).dblclick();
    await expect(page).toHaveURL(/\/reitit\/reitti\/client-102\/muokkaa$/);
    await expect(routeForm(page, 'Muokkaa reittiä').getByLabel('Reitin nimi')).toHaveValue('Kopio – Tuplaklikkaus');

    // Leaving the copy with a change asks first; a double tap on the answer stays in Reitit.
    await routeForm(page, 'Muokkaa reittiä').getByLabel('Reitin nimi').fill('Muutettu kopio');
    let leftTo = /\/reitit\/asiakas\/6$/;
    if (size === phone) {
      await page.getByRole('link', { name: 'Takaisin' }).click();
      leftTo = /\/reitit\/reitti\/client-102$/;
    } else {
      await page.getByRole('navigation', { name: 'Asiakkaat ja reitit' }).getByRole('link', { name: /Hilma Esimerkki/ }).click();
    }
    await page.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' }).getByRole('button', { name: 'Hylkää muutokset' }).dblclick();
    await expect(page).toHaveURL(leftTo);

    // A double tap on the delete confirmation deletes once and shows its message.
    await page.goto('/reitit/reitti/client-6');
    await expect(page.getByText('Ladataan tietoja…')).toHaveCount(0);
    await page.getByRole('button', { name: 'Poista', exact: true }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Poista reitti' }).dblclick();
    await expect(page).toHaveURL(/\/reitit\/asiakas\/6$/);
    await expect(page.getByRole('status')).toContainText('Reitti poistettu.');
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
  }
  expect(problems).toEqual([]);
});

test('the leave question closes on browser Back and resets a form left towards its own address', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openRoutes(page, '/reitit/asiakas/6');
  await page.getByRole('button', { name: 'Uusi asiakasreitti' }).click();
  await routeForm(page).getByLabel('Reitin nimi').fill('Takaisin');
  await tab(page, 'Omat reitit').click();
  await expect(page.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/reitit\/asiakas\/6$/);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);

  await page.getByRole('button', { name: 'Uusi asiakasreitti' }).click();
  await routeForm(page).getByLabel('Reitin nimi').fill('Sama osoite');
  await page.getByRole('button', { name: 'Uusi asiakasreitti' }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Hylkää muutokset' }).click();
  await expect(routeForm(page).getByLabel('Reitin nimi')).toHaveValue('');
  await routeForm(page).getByLabel('Reitin nimi').fill('Uudestaan');
  await tab(page, 'Omat reitit').click();
  await expect(page.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' })).toBeVisible();
  expect(problems).toEqual([]);
});

test('capture GUI-07B route screenshots', async ({ page }) => {
  test.setTimeout(240000);
  const problems = watchErrors(page);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui07b');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const tabs = [
    { name: 'client-routes', address: '/reitit/asiakas/6' },
    { name: 'own-routes', address: '/reitit/omat' },
    { name: 'places', address: '/reitit/kohteet' },
  ];
  const forms = [
    { name: 'new-route', address: '/reitit/uusi?tyyppi=asiakas&asiakas=6' },
    { name: 'edit-route', address: '/reitit/reitti/client-6/muokkaa' },
  ];
  const sizes = [
    { width: 1440, height: 900, forms: true },
    { width: 1920, height: 1080, forms: false },
    { width: 390, height: 844, forms: true },
  ];
  for (const size of sizes) {
    await page.setViewportSize({ width: size.width, height: size.height });
    const views = [...tabs];
    if (size.forms) {
      views.push(...forms);
    }
    if (size.width < 1024) {
      views.push({ name: 'client-routes-list', address: '/reitit' });
    }
    for (const view of views) {
      await openRoutes(page, view.address);
      await page.evaluate(async () => {
        await document.fonts.ready;
      });
      await page.screenshot({
        path: path.join(directory, `routes-${view.name}-${size.width}x${size.height}.png`),
        animations: 'disabled',
        fullPage: true,
      });
    }
  }
  expect(problems).toEqual([]);
});
