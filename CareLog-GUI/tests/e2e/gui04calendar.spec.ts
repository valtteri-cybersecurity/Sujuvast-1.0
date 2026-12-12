import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

// GUI-04 Käynnit: the week and month calendar and the visit search on the shared preview data.
test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

// 12:30 on Tuesday 8 December 2026 in Helsinki. The relative preview visits are placed from it.
const NOW = new Date('2026-12-08T10:30:00Z');
const desktop = { width: 1440, height: 900 };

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

async function openCalendar(page: Page, query = '') {
  await page.clock.setFixedTime(NOW);
  await page.goto(`/kaynnit${query}`);
  await expect(page.getByRole('heading', { level: 1, name: 'Käynnit' })).toBeAttached();
  await expect(page.getByText('Ladataan käyntejä…')).toHaveCount(0);
}

function periodTitle(page: Page) {
  return page.locator('.calendar-nav__title');
}

function visitCard(page: Page, name: string) {
  return page.getByRole('article', { name, exact: true });
}

async function chooseName(page: Page, label: string, text: string, option: string) {
  const field = page.getByRole('combobox', { name: label });
  await field.click();
  await field.fill(text);
  await page.getByRole('listbox', { name: label }).getByRole('option', { name: option, exact: true }).click();
  await expect(field).toHaveValue(option.replace(' arkistoitu', ''));
}

async function clearSearch(page: Page) {
  await page.getByRole('button', { name: 'Tyhjennä hakuehdot' }).first().click();
  await expect(page.getByRole('heading', { name: /^Hakutulokset/ })).toHaveCount(0);
  await expect(periodTitle(page)).toBeVisible();
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

async function setTime(page: Page, field: 'Alkamisaika' | 'Päättymisaika', value: string) {
  const toggle = page.getByRole('form', { name: 'Laajanäkymä' }).getByRole('button', { name: new RegExp(field) });
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') {
    await toggle.click();
  }
  await page.getByLabel(`Kirjoita aika: ${field}`).fill(value);
  await page.getByLabel(`Kirjoita aika: ${field}`).press('Escape');
}

test('the week view is the default and moves between weeks, also over the year boundary', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);

  const sidebar = page.getByLabel('Päänavigaatio');
  await expect(sidebar.getByRole('button', { name: 'Käynnit' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('group', { name: 'Näkymä' }).getByRole('button', { name: 'Viikko' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(periodTitle(page)).toHaveText('vko 50 (7.–13.12.2026)');
  await expect(page.getByLabel('Päivämäärä')).toHaveValue('');
  await expect(page.getByLabel('Päivämäärä').locator('option').first()).toHaveText('7.12.2026 – 13.12.2026');
  for (const day of ['Ma 7.12.', 'Ti 8.12.', 'Ke 9.12.', 'To 10.12.', 'Pe 11.12.', 'La 12.12.', 'Su 13.12.']) {
    await expect(page.getByRole('button', { name: day, exact: true })).toBeVisible();
  }
  await expect(page.getByRole('button', { name: 'Ti 8.12.', exact: true })).toHaveAttribute('aria-current', 'date');
  await expect(page.getByRole('region', { name: 'Sunnuntai 13.12., 0 käyntiä' })).toContainText('Ei sovittuja käyntejä.');
  // The seven visits of Thursday are all in their column, in time order.
  const thursday = page.getByRole('region', { name: 'Torstai 10.12., 7 käyntiä' });
  await expect(thursday.getByRole('article')).toHaveCount(7);
  await expect(thursday.locator('.calendar-visit__time').first()).toHaveText('08:00 – 08:45');
  await expect(thursday.locator('.calendar-visit__time').last()).toHaveText('17:00 – 18:00');
  // The visit planned only for this week has its own strip and no invented day.
  await expect(page.getByRole('region', { name: 'Viikolle suunnitellut' }).getByRole('article')).toHaveCount(1);
  // Today's completed visit is counted; the planned ones are an estimate and the cancelled one is not counted.
  const summary = page.getByRole('region', { name: 'Viikon yhteenveto' });
  await expect(summary).toContainText('Käynnit1suunniteltu 10');
  await expect(summary).toContainText('Työaika1 h');
  await expect(summary).toContainText('Kilometrit6,2 km');
  await expect(summary).toContainText('Tulos32,00 €');
  await expect(page.getByRole('button', { name: 'Tämä viikko' })).toHaveCount(0);

  await page.getByRole('button', { name: 'Edellinen viikko' }).click();
  await expect(periodTitle(page)).toHaveText('vko 49 (30.11.–6.12.2026)');
  await expect(page).toHaveURL(/pvm=2026-11-30/);
  // A week across a month boundary: Monday is in November, Sunday in December.
  await expect(page.getByRole('region', { name: 'Maanantai 30.11., 1 käynti' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Sunnuntai 6.12., 1 käynti' })).toBeVisible();
  await page.getByRole('button', { name: 'Tämä viikko' }).click();
  await expect(periodTitle(page)).toHaveText('vko 50 (7.–13.12.2026)');
  await page.getByRole('button', { name: 'Seuraava viikko' }).click();
  await expect(periodTitle(page)).toHaveText('vko 51 (14.–20.12.2026)');

  // The year boundary: 2026 has a week 53 that ends in January 2027.
  await openCalendar(page, '?pvm=2026-12-30');
  await expect(periodTitle(page)).toHaveText('vko 53 (28.12.2026–3.1.2027)');
  await expect(page.getByRole('region', { name: 'Viikolle suunnitellut' })).toContainText('Esimerkkiasiakas 3');
  await expect(page.getByRole('region', { name: 'Torstai 31.12., 1 käynti' })).toContainText('Pena Esimerkki');
  await expect(page.getByRole('region', { name: 'Lauantai 2.1., 1 käynti' })).toContainText('Hilma Esimerkki');
  await page.getByRole('button', { name: 'Seuraava viikko' }).click();
  await expect(periodTitle(page)).toHaveText('vko 1 (4.–10.1.2027)');
  await page.getByRole('button', { name: 'Edellinen viikko' }).click();
  await expect(periodTitle(page)).toHaveText('vko 53 (28.12.2026–3.1.2027)');
  // The state survives a reload without any browser storage.
  await page.reload();
  await expect(periodTitle(page)).toHaveText('vko 53 (28.12.2026–3.1.2027)');
  expect(await page.evaluate(() => window.localStorage.length + window.sessionStorage.length)).toBe(0);
  expect(problems).toEqual([]);
});

test('the month view shows every day with its count and opens a day with all of its visits', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);
  await page.getByRole('group', { name: 'Näkymä' }).getByRole('button', { name: 'Kuukausi' }).click();
  await expect(periodTitle(page)).toHaveText('Joulukuu 2026');
  await expect(page).toHaveURL(/nakyma=kuukausi/);
  const grid = page.getByRole('table');
  await expect(grid.getByRole('rowheader')).toHaveText(['49', '50', '51', '52', '53']);
  const busy = grid.getByRole('button', { name: '10.12.2026, 7 käyntiä' });
  await expect(busy).toContainText('+4');
  await expect(grid.getByRole('button', { name: '8.12.2026, 1 käynti' })).toHaveAttribute('aria-current', 'date');
  await expect(page.getByRole('region', { name: 'Kuukauden yhteenveto' })).toBeVisible();

  await busy.click();
  const dialog = page.getByRole('dialog', { name: 'To 10.12.2026' });
  await expect(dialog).toContainText('7 käyntiä');
  await expect(dialog.getByRole('article')).toHaveCount(7);
  await expect(page).toHaveURL(/paiva=2026-12-10/);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(busy).toBeFocused();

  await page.getByRole('button', { name: 'Seuraava kuukausi' }).click();
  await expect(periodTitle(page)).toHaveText('Tammikuu 2027');
  await expect(grid.getByRole('rowheader').first()).toHaveText('53');
  await page.getByRole('button', { name: 'Tämä kuukausi' }).click();
  await expect(periodTitle(page)).toHaveText('Joulukuu 2026');
  expect(problems).toEqual([]);
});

test('the year view shows twelve months, moves between years and opens a month', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Käynnit');
  const toggle = page.getByRole('group', { name: 'Näkymä' });
  await expect(toggle.getByRole('button')).toHaveText(['Viikko', 'Kuukausi', 'Vuosi']);
  await toggle.getByRole('button', { name: 'Vuosi' }).click();
  await expect(toggle.getByRole('button', { name: 'Vuosi' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(/nakyma=vuosi/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Käynnit');
  await expect(periodTitle(page)).toHaveText('Vuosi 2026');
  await expect(page.getByLabel('Päivämäärä').locator('option').first()).toHaveText('1.1.2026 – 31.12.2026');
  await expect(page.getByRole('button', { name: 'Tämä vuosi' })).toHaveCount(0);

  const months = page.getByRole('list', { name: 'Vuoden 2026 kuukaudet' });
  await expect(months.getByRole('listitem')).toHaveCount(12);
  await expect(months.getByRole('heading', { level: 2 })).toHaveText([
    'Tammikuu 2026',
    'Helmikuu 2026',
    'Maaliskuu 2026',
    'Huhtikuu 2026',
    'Toukokuu 2026',
    'Kesäkuu 2026',
    'Heinäkuu 2026',
    'Elokuu 2026',
    'Syyskuu 2026',
    'Lokakuu 2026',
    'Marraskuu 2026',
    'Joulukuu 2026',
  ]);
  // The current month has the gold highlight and is marked for assistive technology.
  const december = months.getByRole('listitem').nth(11);
  await expect(december).toHaveClass(/calendar-year__month--current/);
  await expect(december.getByRole('button', { name: 'Joulukuu 2026' })).toHaveAttribute('aria-current', 'date');
  await expect(december).toContainText('Käynnit:4suunniteltu 17');
  // June: seven completed visits, 222,00 € income less no expenses.
  const june = months.getByRole('listitem').nth(5);
  await expect(june).toContainText('Käynnit:7suunniteltu 1');
  await expect(june).toContainText('Tulos:222,00 €');
  // April has a completed visit without a price, so its result is not invented.
  await expect(months.getByRole('listitem').nth(3)).toContainText('Tulos:Ei saatavilla');
  await expect(months.getByRole('listitem').nth(6)).not.toHaveClass(/calendar-year__month--current/);
  await expect(page.getByRole('region', { name: 'Vuoden yhteenveto' })).toContainText('Käynnit25');

  await page.getByRole('button', { name: 'Seuraava vuosi' }).click();
  await expect(periodTitle(page)).toHaveText('Vuosi 2027');
  await expect(page.getByRole('list', { name: 'Vuoden 2027 kuukaudet' }).getByRole('listitem').first()).toContainText(
    'Käynnit:0suunniteltu 4',
  );
  await expect(page.getByRole('list', { name: 'Vuoden 2027 kuukaudet' }).getByRole('listitem').nth(1)).toContainText(
    'Käynnit:0Työaika:0 minKilometrit:0 kmTulos:0,00 €',
  );
  await page.getByRole('button', { name: 'Tämä vuosi' }).click();
  await expect(periodTitle(page)).toHaveText('Vuosi 2026');
  await page.getByRole('button', { name: 'Edellinen vuosi' }).click();
  await expect(periodTitle(page)).toHaveText('Vuosi 2025');
  await expect(page).toHaveURL(/pvm=2025-01-01/);
  await periodTitle(page).click();
  await page.locator('#calendar-pick-year').selectOption('2026');
  await expect(periodTitle(page)).toHaveText('Vuosi 2026');

  // A click anywhere on a month card opens that month in the month view.
  await page.getByRole('list', { name: 'Vuoden 2026 kuukaudet' }).getByRole('listitem').nth(5).click({ position: { x: 300, y: 40 } });
  await expect(periodTitle(page)).toHaveText('Kesäkuu 2026');
  await expect(toggle.getByRole('button', { name: 'Kuukausi' })).toHaveAttribute('aria-pressed', 'true');
  await expect(page).toHaveURL(/nakyma=kuukausi&pvm=2026-06-01/);
  await page.goBack();
  await expect(periodTitle(page)).toHaveText('Vuosi 2026');
  // The keyboard reaches the month buttons.
  const march = page.getByRole('button', { name: 'Maaliskuu 2026' });
  await march.focus();
  await page.keyboard.press('Enter');
  await expect(periodTitle(page)).toHaveText('Maaliskuu 2026');
  expect(problems).toEqual([]);
});

test('the seven search use cases work through the filters and search all visits', async ({ page }) => {
  test.setTimeout(180000);
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);
  const results = page.getByRole('region', { name: /^Hakutulokset/ });

  // 1: every past visit of Pena.
  await chooseName(page, 'Asiakas', 'pen', 'Pena Esimerkki');
  await page.getByLabel('Päivämäärä').selectOption('past');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (12)' })).toBeVisible();
  await expect(results.getByRole('definition').first()).toHaveText('12 käyntiä');
  await clearSearch(page);

  // 2: every future visit of Pena.
  await chooseName(page, 'Asiakas', 'Pena', 'Pena Esimerkki');
  await page.getByLabel('Päivämäärä').selectOption('upcoming');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (5)' })).toBeVisible();

  // 3: Pena in a range, both ends included.
  await page.getByLabel('Päivämäärä').selectOption('range');
  await page.getByLabel('Alkaen').fill('2026-06-17');
  await page.getByLabel('Päättyen').fill('2026-07-01');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (3)' })).toBeVisible();

  // 4: Pena with Kaupassa käynti, over all time.
  await page.getByLabel('Päivämäärä').selectOption('');
  await chooseName(page, 'Palvelu', 'kaup', 'Kaupassa käynti');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (8)' })).toBeVisible();
  await clearSearch(page);

  // 5: Pankkiasiointi of every client in June 2026, completed only.
  await chooseName(page, 'Palvelu', 'pankki', 'Pankkiasiointi');
  await page.getByLabel('Päivämäärä').selectOption('month-year');
  await page.locator('#calendar-month').selectOption('6');
  await page.locator('#calendar-year').selectOption('2026');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (8)' })).toBeVisible();
  await page.getByRole('button', { name: /Lisävalinnat/ }).click();
  await page.getByLabel('Tila').selectOption('completed');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (6)' })).toBeVisible();
  const figures = results.getByRole('list', { name: 'Hakutulosten yhteenveto' });
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Eri asiakkaita3');
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Toteutuneet6');
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Suunnitellut0');
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Työaika4 h 30 min');
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Tulos162,00 €');
  expect(await figures.count()).toBe(0);
  const groups = results.getByRole('list', { name: 'Käynnit asiakkaittain' });
  await expect(groups.locator('.calendar-results__group-toggle', { hasText: 'Aino Esimerkki' })).toContainText('1 käynti');
  await expect(groups.locator('.calendar-results__group-toggle', { hasText: 'Hilma Esimerkki' })).toContainText('2 käyntiä');
  const pena = groups.locator('.calendar-results__group-toggle', { hasText: 'Pena Esimerkki' });
  await expect(pena).toContainText('3 käyntiä');
  await pena.click();
  await expect(pena).toHaveAttribute('aria-expanded', 'true');
  await expect(groups.getByRole('article')).toHaveCount(3);
  await expect(page).toHaveURL(/auki=5/);
  await page.getByRole('group', { name: 'Ryhmittely' }).getByRole('button', { name: 'Palvelu' }).click();
  await expect(results.getByRole('list', { name: 'Käynnit palveluittain' }).getByRole('listitem')).toHaveCount(1);
  await clearSearch(page);

  // 6: completed Siivous visits of 2026.
  await chooseName(page, 'Palvelu', 'siiv', 'Siivous');
  await page.getByLabel('Päivämäärä').selectOption('month-year');
  await page.locator('#calendar-month').selectOption('');
  await page.locator('#calendar-year').selectOption('2026');
  await page.getByLabel('Tila').selectOption('completed');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (6)' })).toBeVisible();
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Tulos356,50 €');
  // In 2025 one visit has unknown expenses, so Tulos is not shown.
  await page.locator('#calendar-year').selectOption('2025');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (3)' })).toBeVisible();
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('TulosEi saatavilla');
  await clearSearch(page);

  // 7: every visit of a client regardless of service or time; an archived client is found too.
  await chooseName(page, 'Asiakas', 'Pena', 'Pena Esimerkki');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (17)' })).toBeVisible();
  await chooseName(page, 'Asiakas', 'arkist', 'Arkistoitu esimerkkiasiakas arkistoitu');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (2)' })).toBeVisible();

  // A combination with no match says so and offers the way back.
  await page.getByLabel('Päivämäärä').selectOption('upcoming');
  await expect(page.getByRole('heading', { name: 'Hakutulokset (0)' })).toBeVisible();
  await expect(results).toContainText('Hakuehtoja vastaavia käyntejä ei löytynyt.');
  await results.getByRole('button', { name: 'Tyhjennä hakuehdot' }).click();
  await expect(periodTitle(page)).toHaveText('vko 50 (7.–13.12.2026)');
  expect(problems).toEqual([]);
});

test('visits are added, edited, copied, completed, cancelled and deleted in the shared preview data', async ({ page }) => {
  test.setTimeout(240000);
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);

  // Add: Lisää käynti uses the day chosen by its heading.
  await page.getByRole('button', { name: 'Ti 8.12.', exact: true }).click();
  await page.getByRole('button', { name: 'Lisää käynti' }).click();
  await expect(page).toHaveURL(/\/luo-kaynti\?tila=laaja&pvm=2026-12-08/);
  const plan = page.getByRole('form', { name: 'Laajanäkymä' });
  await expect(plan.getByLabel('Päivämäärä')).toHaveValue('2026-12-08');
  await plan.getByLabel('Asiakas', { exact: true }).selectOption('6');
  await plan.getByLabel('Palvelu', { exact: true }).selectOption('7');
  await setTime(page, 'Alkamisaika', '1600');
  await setTime(page, 'Päättymisaika', '1700');
  await plan.getByRole('button', { name: 'Tallenna käynti' }).click();
  await expect(page).toHaveURL(/\/kaynnit\?paiva=2026-12-08$/);
  await expect(page.getByRole('status').first()).toContainText('Käynti tallennettu.');
  await expect(visitCard(page, 'Hilma Esimerkki, Siivous, Ti 8.12.2026, 16:00 – 17:00')).toContainText('Suunniteltu');

  // Edit a planned visit in the detailed view.
  await visitCard(page, 'Pena Esimerkki, Kaupassa käynti, Ke 9.12.2026, 10:00 – 11:00')
    .getByRole('button', { name: /^Muokkaa/ })
    .click();
  await expect(page).toHaveURL(/tila=laaja&muokkaa=305/);
  await expect(page.getByRole('heading', { level: 1, name: 'Muokkaa käyntiä' })).toBeVisible();
  await expect(page.locator('.visit-modes')).toHaveCount(0);
  await expect(plan.getByLabel('Asiakas', { exact: true })).toHaveValue('5');
  await expect(plan.getByLabel('Päivämäärä')).toHaveValue('2026-12-09');
  await setTime(page, 'Alkamisaika', '1300');
  await setTime(page, 'Päättymisaika', '1400');
  await plan.getByRole('button', { name: 'Tallenna käynti' }).click();
  await expect(page).toHaveURL(/\/kaynnit/);
  const edited = 'Pena Esimerkki, Kaupassa käynti, Ke 9.12.2026, 13:00 – 14:00';
  await expect(visitCard(page, edited)).toBeVisible();

  // Copy it as the base of a new visit on another day.
  await visitCard(page, edited).getByRole('button', { name: /^Kopioi/ }).click();
  await expect(page).toHaveURL(/tila=laaja&kopioi=305/);
  await expect(page.getByRole('heading', { level: 1, name: 'Luo käynti' })).toBeVisible();
  await expect(plan.getByLabel('Päivämäärä')).toHaveValue('');
  await plan.getByLabel('Päivämäärä').fill('2026-12-12');
  await plan.getByRole('button', { name: 'Tallenna käynti' }).click();
  await expect(visitCard(page, 'Pena Esimerkki, Kaupassa käynti, La 12.12.2026, 13:00 – 14:00')).toBeVisible();
  await expect(visitCard(page, edited)).toBeVisible();

  // Mark yesterday's planned visit completed from its details.
  const yesterday = 'Esimerkkiasiakas 1, Asiakaskäynti, Ma 7.12.2026, 14:00 – 15:00';
  await visitCard(page, yesterday).locator('.calendar-visit__main').click();
  const details = page.getByRole('dialog', { name: 'Käynnin tiedot' });
  await expect(details).toContainText('Suunniteltu');
  await details.getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  await expect(page).toHaveURL(/tila=toteutunut&kaynti=101/);
  const completion = page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
  await expect(completion.locator('.visit-pick[aria-pressed="true"]')).toContainText('Asiakaskäynti');
  await completion.getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  await expect(page).toHaveURL(/\/kaynnit/);
  await expect(page.getByRole('status').first()).toContainText('Käynti merkitty toteutuneeksi.');
  await expect(visitCard(page, yesterday)).toContainText('Toteutunut');

  // Cancel a planned visit behind a confirmation.
  const cancelled = 'Aino Esimerkki, Kaupassa käynti, To 10.12.2026, 12:30 – 13:30';
  await visitCard(page, cancelled).locator('.calendar-visit__main').click();
  await details.getByRole('button', { name: 'Peru käynti' }).click();
  const confirmCancel = page.getByRole('alertdialog', { name: 'Perutaanko käynti?' });
  await confirmCancel.getByRole('button', { name: 'Peru käynti' }).click();
  await expect(page.getByRole('status').first()).toContainText('Käynti peruttu.');
  await page.getByRole('dialog', { name: 'Käynnin tiedot' }).getByRole('button', { name: 'Sulje' }).click();
  await expect(visitCard(page, cancelled)).toContainText('Peruttu');

  // Delete in the development preview behind a confirmation; Escape keeps the visit.
  const removed = 'Hilma Esimerkki, Kaupassa käynti, To 10.12.2026, 17:00 – 18:00';
  const removeButton = visitCard(page, removed).getByRole('button', { name: /^Poista/ });
  await removeButton.click();
  const confirmDelete = page.getByRole('alertdialog', { name: 'Poistetaanko käynti?' });
  await expect(confirmDelete).toContainText('kehitysesikatselun toiminto');
  await page.keyboard.press('Escape');
  await expect(confirmDelete).toHaveCount(0);
  await expect(removeButton).toBeFocused();
  await removeButton.click();
  await confirmDelete.getByRole('button', { name: 'Poista käynti' }).click();
  await expect(visitCard(page, removed)).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Torstai 10.12., 6 käyntiä' })).toBeVisible();

  // The same data in Luo käynti: the completed visit has left the planned list, the new one is there.
  await page.getByLabel('Päänavigaatio').getByRole('button', { name: 'Etusivu' }).click();
  await page.getByRole('button', { name: 'Luo käynti' }).first().click();
  await page.locator('.visit-modes').getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  const picks = page.getByRole('form', { name: 'Merkitse toteutuneeksi' }).locator('.visit-pick');
  await expect(picks.filter({ hasText: 'Siivous' })).toContainText('Hilma Esimerkki');
  await expect(picks.filter({ hasText: 'Asiakaskäynti' })).toHaveCount(0);
  expect(problems).toEqual([]);
});

test('a completed visit is supplemented in the completion form', async ({ page }) => {
  const problems = watchErrors(page);
  await page.setViewportSize(desktop);
  await openCalendar(page);
  const today = 'Aino Esimerkki, Asiakaskäynti, Ti 8.12.2026, 08:00 – 09:00';
  await visitCard(page, today).getByRole('button', { name: /^Muokkaa/ }).click();
  await expect(page).toHaveURL(/tila=toteutunut&muokkaa=304/);
  const completion = page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
  await expect(page.getByRole('heading', { level: 1, name: 'Muokkaa käyntiä' })).toBeVisible();
  await expect(completion.getByLabel('Täytä manuaalisesti')).toBeChecked();
  await completion.getByRole('textbox', { name: 'Muistiinpanot' }).fill('Lisätty jälkikäteen.');
  await completion.getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
  await expect(page).toHaveURL(/\/kaynnit/);
  await expect(page.getByRole('status').first()).toContainText('Käynnin tiedot tallennettu.');
  await visitCard(page, today).locator('.calendar-visit__main').click();
  await expect(page.getByRole('dialog', { name: 'Käynnin tiedot' })).toContainText('Lisätty jälkikäteen.');
  // The recorded kilometres stay, as Kirjaa matka started off.
  await expect(page.getByRole('dialog', { name: 'Käynnin tiedot' })).toContainText('6,2 km');
  expect(problems).toEqual([]);
});

test('a phone shows a day strip, the chosen day and the search in its own panel without overflow', async ({ page }) => {
  test.setTimeout(180000);
  const problems = watchErrors(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await openCalendar(page);
  const bar = page.getByRole('navigation', { name: 'Alanavigaatio' });
  await expect(bar.getByRole('button', { name: 'Käynnit' })).toHaveAttribute('aria-current', 'page');
  const strip = page.getByRole('group', { name: 'Viikon päivät' });
  await expect(strip.getByRole('button')).toHaveCount(7);
  await expect(strip.getByRole('button', { name: 'Tiistai 8.12., 1 käynti' })).toHaveAttribute('aria-pressed', 'true');
  await strip.getByRole('button', { name: 'Torstai 10.12., 7 käyntiä' }).click();
  await expect(page.getByRole('region', { name: 'Torstai 10.12.' }).getByRole('article')).toHaveCount(7);
  const firstEdit = page.getByRole('region', { name: 'Torstai 10.12.' }).getByRole('button', { name: /^Muokkaa/ }).first();
  const editBox = await firstEdit.boundingBox();
  expect(editBox?.width).toBeGreaterThanOrEqual(44);
  expect(editBox?.height).toBeGreaterThanOrEqual(44);

  await page.getByRole('group', { name: 'Näkymä' }).getByRole('button', { name: 'Kuukausi' }).click();
  await page.getByRole('table').getByRole('button', { name: '10.12.2026, 7 käyntiä' }).click();
  await expect(page.getByRole('dialog', { name: 'To 10.12.2026' }).getByRole('article')).toHaveCount(7);
  await page.getByRole('dialog', { name: 'To 10.12.2026' }).getByRole('button', { name: 'Sulje' }).click();

  await page.getByRole('button', { name: 'Haku', exact: true }).click();
  await chooseName(page, 'Palvelu', 'pankki', 'Pankkiasiointi');
  await page.getByLabel('Päivämäärä').selectOption('month-year');
  await page.locator('#calendar-month').selectOption('6');
  await page.locator('#calendar-year').selectOption('2026');
  await page.getByRole('button', { name: /Lisävalinnat/ }).click();
  await page.getByLabel('Tila').selectOption('completed');
  await expect(page.getByRole('button', { name: 'Haku (3)' })).toBeVisible();
  await page.getByRole('button', { name: 'Haku (3)' }).click();
  await expect(page.getByRole('heading', { name: 'Hakutulokset (6)' })).toBeInViewport();
  await expect(page.getByLabel('Hakutulosten yhteenveto')).toContainText('Eri asiakkaita3');

  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 800 });
    for (const query of ['', '?nakyma=kuukausi', '?nakyma=vuosi', '?aika=kuukausi&vuosi=2026&kk=6&palvelu=6&auki=5', '?kaynti=304']) {
      await openCalendar(page, query);
      expect(await horizontalOverflow(page), `${width} ${query}`).toBeLessThanOrEqual(0);
    }
  }
  expect(problems).toEqual([]);
});

test('capture GUI-04 calendar screenshots', async ({ page }) => {
  test.setTimeout(240000);
  const problems = watchErrors(page);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui04');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const views = [
    { name: 'week', query: '' },
    { name: 'month', query: '?nakyma=kuukausi' },
    { name: 'year', query: '?nakyma=vuosi' },
    { name: 'search', query: '?aika=kuukausi&vuosi=2026&kk=6&palvelu=6&tila=toteutunut&auki=5' },
  ];
  const sizes = [
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
    { width: 390, height: 844 },
    { width: 360, height: 800 },
  ];
  for (const size of sizes) {
    await page.setViewportSize(size);
    for (const view of views) {
      await openCalendar(page, view.query);
      await page.evaluate(async () => {
        await document.fonts.ready;
      });
      await page.screenshot({
        path: path.join(directory, `calendar-${view.name}-${size.width}x${size.height}.png`),
        animations: 'disabled',
        fullPage: true,
      });
    }
  }
  expect(problems).toEqual([]);
});
