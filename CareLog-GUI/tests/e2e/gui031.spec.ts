import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

const viewports = [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
  { width: 412, height: 915 },
  { width: 430, height: 932 },
];

async function box(locator: Locator) {
  const result = await locator.boundingBox();
  if (!result) {
    throw new Error('Element is not rendered.');
  }
  return result;
}

async function expectNoBottomBar(page: Page) {
  await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toHaveCount(0);
  const reserved = await page.locator('.app-workspace').evaluate((element) => window.getComputedStyle(element).paddingBottom);
  expect(reserved).toBe('0px');
}

// The default form is wholly on the first screen and the page cannot even be scrolled.
async function expectWholeFormOnScreen(page: Page, height: number, label: string) {
  const save = await box(page.getByRole('button', { name: 'Tallenna käynti' }));
  console.log(`${label}: save bottom ${Math.round(save.y + save.height)}, screen ${height}`);
  expect(save.y + save.height, label).toBeLessThanOrEqual(height);
  expect(await page.evaluate(() => window.scrollY), label).toBe(0);
  const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
  expect(scrollable, label).toBeLessThanOrEqual(0);
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflowing = await page.evaluate(() => {
    const names: string[] = [];
    if (document.documentElement.scrollWidth > window.innerWidth) {
      names.push('document');
    }
    // The page hides horizontal overflow, so clipped controls are measured one by one.
    for (const element of Array.from(document.querySelectorAll('button, input, select, textarea'))) {
      const rect = element.getBoundingClientRect();
      if (rect.width > 1 && !element.closest('.mobile-drawer-layer')) {
        if (rect.left < -0.5 || rect.right > window.innerWidth + 0.5) {
          names.push(element.outerHTML.slice(0, 80));
        }
      }
    }
    return names;
  });
  expect(overflowing).toEqual([]);
}

async function expectTouchTargets(page: Page, selector: string) {
  for (const control of await page.locator(selector).all()) {
    const size = await box(control);
    expect(size.height).toBeGreaterThanOrEqual(43.5);
    expect(size.width).toBeGreaterThanOrEqual(43.5);
  }
}

test('login fields and button are visible without scrolling', async ({ page }) => {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    await page.goto('/kirjaudu');
    const controls = [
      page.getByRole('radio', { name: 'Alias' }),
      page.getByLabel('Sähköposti tai käyttäjätunnus'),
      page.getByLabel('Salasana', { exact: true }),
      page.getByRole('button', { name: 'Näytä salasana' }),
      page.getByRole('button', { name: 'Kirjaudu sisään' }),
      page.getByRole('button', { name: 'Unohditko salasanan?' }),
    ];
    for (const control of controls) {
      await expect(control, `${viewport.width}x${viewport.height}`).toBeInViewport({ ratio: 1 });
    }
    await expectNoHorizontalOverflow(page);
    await expectTouchTargets(page, '.login-form button:visible, .text-input-shell:visible');
    // Senior friendly profile choice: texts at least 18 px, cards at least 48 px high.
    for (const text of await page.locator('.login-profile__title, .login-profile__name, .login-profile__note').all()) {
      const size = await text.evaluate((element) => parseFloat(window.getComputedStyle(element).fontSize));
      expect(size, `${viewport.width}x${viewport.height}`).toBeGreaterThanOrEqual(18);
    }
    for (const card of await page.locator('.login-profile__option').all()) {
      expect((await box(card)).height, `${viewport.width}x${viewport.height}`).toBeGreaterThanOrEqual(48);
    }
    await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toHaveCount(0);
  }
});

test('bottom navigation is fixed, equal, readable and never covers content', async ({ page }) => {
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/etusivu');
    const bar = page.getByRole('navigation', { name: 'Alanavigaatio' });
    const barBox = await box(bar);
    expect(barBox.y + barBox.height, label).toBeCloseTo(viewport.height, 0);

    // Luo käynti, Käynnit and Raportit; Luo matka was removed by the owner.
    const items = await bar.getByRole('button').all();
    expect(items).toHaveLength(3);
    const widths: number[] = [];
    for (const item of items) {
      widths.push(Math.round((await box(item)).width));
      const clipped = await item.evaluate((element) => {
        const text = element.querySelector('span') as HTMLElement;
        return text.scrollWidth > element.clientWidth || element.scrollHeight > element.clientHeight;
      });
      expect(clipped, label).toBe(false);
    }
    expect(Math.max(...widths) - Math.min(...widths), label).toBeLessThanOrEqual(1);
    await expectTouchTargets(page, '.bottom-nav button');

    // At the end of the page the last card sits above the bar.
    await page.evaluate(() => window.scrollTo({ top: document.body.scrollHeight, behavior: 'instant' }));
    const lastBox = await box(page.locator('.home-page__details > :last-child'));
    expect(lastBox.y + lastBox.height, label).toBeLessThanOrEqual((await box(bar)).y + 0.5);
    await expectNoHorizontalOverflow(page);
  }
});

test('the visit view has no bottom bar and shows the whole form at once', async ({ page }) => {
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    await expectNoBottomBar(page);
    await expectWholeFormOnScreen(page, viewport.height, label);
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await expectWholeFormOnScreen(page, viewport.height, `${label} filled`);
  }
});

test('the header menu of the visit view reaches every destination it lists', async ({ page }) => {
  // Every viewport opens each implemented view, the visits view included.
  test.setTimeout(120000);
  const labels = ['Etusivu', 'Käynnit', 'Asiakkaat', 'Palvelut', 'Reitit', 'Kuittivarasto', 'Raportit', 'Asetukset', 'Kirjaudu ulos'];
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    const menu = page.getByRole('dialog', { name: 'Päävalikko' });
    for (const name of labels) {
      await expect(menu.getByRole('button', { name }), `${label} ${name}`).toBeInViewport();
    }

    for (const name of ['Asetukset']) {
      await menu.getByRole('button', { name }).click();
      await expect(page.getByRole('status'), label).toContainText(`Toiminto '${name}' otetaan käyttöön`);
      await page.getByRole('button', { name: 'Avaa valikko' }).click();
    }
    // The visits, client, service, route and report views are implemented: the menu opens them.
    await menu.getByRole('button', { name: 'Käynnit' }).click();
    await expect(page, label).toHaveURL(/kaynnit$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Käynnit' }), label).toBeAttached();
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Asiakkaat' }).click();
    await expect(page, label).toHaveURL(/asiakkaat$/);
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Palvelut' }).click();
    await expect(page, label).toHaveURL(/palvelut$/);
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Reitit' }).click();
    await expect(page, label).toHaveURL(/reitit$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Reitit' }), label).toBeAttached();
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Raportit' }).click();
    await expect(page, label).toHaveURL(/raportit$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Raportit' }), label).toBeAttached();
    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Kirjaudu ulos' }).click();
    await expect(page, label).toHaveURL(/kirjaudu$/);

    await page.goto('/luo-kaynti');
    await page.getByRole('button', { name: 'Avaa valikko' }).click();
    await menu.getByRole('button', { name: 'Etusivu' }).click();
    await expect(page, label).toHaveURL(/etusivu$/);
    await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toBeVisible();
  }
});

test('a safe-area inset is respected with and without the bar', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/etusivu');
  await expect(page.locator('meta[name="viewport"]')).toHaveAttribute('content', /viewport-fit=cover/);
  const bar = page.locator('.bottom-nav');
  const before = await box(bar);
  await page.addStyleTag({ content: ':root { --safe-area-bottom: 34px !important; }' });
  expect((await box(bar)).height - before.height).toBeCloseTo(34, 0);
  const item = await box(bar.getByRole('button').first());
  expect(item.y + item.height).toBeLessThanOrEqual(844 - 34);

  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/luo-kaynti');
  await page.addStyleTag({ content: ':root { --safe-area-bottom: 34px !important; }' });
  const save = await box(page.getByRole('button', { name: 'Tallenna käynti' }));
  expect(save.y + save.height).toBeLessThanOrEqual(568 - 34);
  await page.getByRole('button', { name: /Alkamisaika/ }).click();
  const menu = await box(page.locator('.visit-time__panel:visible'));
  expect(menu.y + menu.height).toBeLessThanOrEqual(568 - 34);
});

test('compact quick entry fits typical screens and stays usable on small ones', async ({ page }) => {
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');

    await expectWholeFormOnScreen(page, viewport.height, label);
    const start = await box(page.getByRole('button', { name: /Alkamisaika/ }));
    const end = await box(page.getByRole('button', { name: /Päättymisaika/ }));
    expect(Math.abs(start.y - end.y), label).toBeLessThan(1);
    await expectNoHorizontalOverflow(page);
    await expectTouchTargets(page, '.visit-page button:visible, .visit-control:visible');

    // Every expanded part must stay inside the screen as well.
    await page.getByRole('button', { name: 'Muu päivä' }).click();
    await page.getByRole('button', { name: /Päättymisaika/ }).click();
    await expectNoHorizontalOverflow(page);
    await expectTouchTargets(page, '.visit-page button:visible, .visit-control:visible');
    await page.getByRole('button', { name: '12:00', exact: true }).click();
    await expectTouchTargets(page, '.visit-time__hours button:visible, .visit-time__back');
    await page.getByRole('button', { name: '12:15', exact: true }).click();
    await page.getByRole('button', { name: 'Muistiinpanot' }).click();
    await expectNoHorizontalOverflow(page);
  }
});

test('the save button stays visible when the browser bars take height', async ({ page }) => {
  for (const viewport of [{ width: 375, height: 548 }, { width: 390, height: 664 }, { width: 360, height: 560 }]) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await expectWholeFormOnScreen(page, viewport.height, label);
  }
});

test('an error in a closed time field is shown, focused and reachable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 664 });
  await page.goto('/luo-kaynti');
  await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
  await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
  const end = page.getByRole('button', { name: /Päättymisaika/ });
  await end.click();
  await page.getByLabel('Kirjoita aika: Päättymisaika').fill('800');
  await page.keyboard.press('Enter');
  await expect(page.locator('.visit-time__panel:visible')).toHaveCount(0);

  await page.getByRole('button', { name: 'Tallenna käynti' }).click();

  await expect(page.getByRole('alert')).toHaveText('Päättymisajan on oltava alkamisajan jälkeen.');
  await expect(end).toBeFocused();
  await expect(page.locator('.visit-time__panel:visible')).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Käynti tallennettu' })).toHaveCount(0);
  await page.evaluate(() => window.scrollTo({ top: document.body.scrollHeight, behavior: 'instant' }));
  const save = await box(page.getByRole('button', { name: 'Tallenna käynti' }));
  expect(save.y + save.height).toBeLessThanOrEqual(664);
});

test('compact home shows the welcome card and all upcoming visits at once', async ({ page }) => {
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/etusivu');
    // The page name remains for screen readers but takes no visible space.
    const heading = page.getByRole('heading', { level: 1, name: 'Etusivu' });
    await expect(heading).toHaveCount(1);
    expect((await box(page.locator('.mobile-home-heading'))).width, label).toBeLessThanOrEqual(1);

    await expect(page.locator('.upcoming-visits__item')).toHaveCount(3);
    const section = await box(page.locator('.upcoming-visits'));
    const bar = await box(page.locator('.bottom-nav'));
    console.log(`${label}: upcoming visits bottom ${Math.round(section.y + section.height)}, bar top ${Math.round(bar.y)}`);
    await expect(page.locator('.mobile-welcome')).toBeInViewport({ ratio: 1 });
    expect(section.y + section.height, label).toBeLessThanOrEqual(bar.y);
    await expectNoHorizontalOverflow(page);
  }
});

test('compact selection fields need no visible headings', async ({ page }) => {
  for (const viewport of viewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    for (const name of ['Asiakas', 'Palvelu']) {
      const heading = await box(page.getByRole('heading', { name, exact: true }));
      expect(heading.height, label).toBeLessThanOrEqual(1);
      await expect(page.getByRole('combobox', { name, exact: true })).toBeVisible();
    }
    await expect(page.getByLabel('Asiakas', { exact: true }).locator('option').first()).toHaveText('Valitse asiakas');
    await expect(page.getByLabel('Palvelu', { exact: true }).locator('option').first()).toHaveText('Valitse palvelu');

    // The price label stays visible and does not collide with the customer field.
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    const priceLabel = await box(page.getByText('Hinta €/h'));
    const client = await box(page.getByLabel('Asiakas', { exact: true }));
    expect(priceLabel.height, label).toBeGreaterThanOrEqual(12);
    expect(priceLabel.y, label).toBeGreaterThanOrEqual(client.y + client.height - 1);
  }
});

test('compact visit creation has no visible page heading', async ({ page }) => {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    await page.goto('/luo-kaynti');
    await expect(page.getByRole('heading', { level: 1, name: 'Luo käynti' })).toHaveCount(1);
    const heading = await box(page.locator('.page-header'));
    expect(heading.width).toBeLessThanOrEqual(1);
    expect(heading.height).toBeLessThanOrEqual(1);
  }
});

test('compact time menus float over the form and stay fully on screen', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const field of ['Alkamisaika', 'Päättymisaika']) {
      const label = `${field} ${viewport.width}x${viewport.height}`;
      await page.goto('/luo-kaynti');
      await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
      const form = page.getByRole('form', { name: 'Pikamerkintä' });
      const closedHeight = (await box(form)).height;
      const toggle = page.getByRole('button', { name: new RegExp(field) });
      await toggle.click();

      const panel = page.locator('.visit-time__panel:visible');
      await expect(panel, label).toHaveCount(1);
      expect((await box(form)).height, label).toBeCloseTo(closedHeight, 0);
      const header = await box(page.locator('.mobile-header'));

      async function expectInside(stage: string) {
        const menu = await box(panel);
        expect(menu.y, `${label} ${stage}`).toBeGreaterThanOrEqual(header.y + header.height - 0.5);
        expect(menu.y + menu.height, `${label} ${stage}`).toBeLessThanOrEqual(viewport.height + 0.5);
        expect(menu.x, `${label} ${stage}`).toBeGreaterThanOrEqual(0);
        expect(menu.x + menu.width, `${label} ${stage}`).toBeLessThanOrEqual(viewport.width);
        // Nothing has to be scrolled inside the menu on these screens.
        const hidden = await panel.evaluate((element) => element.scrollHeight - element.clientHeight);
        expect(hidden, `${label} ${stage}`).toBeLessThanOrEqual(1);
      }

      await expectInside('hours');
      await expect(page.getByRole('group', { name: `${field}: valitse minuutit` })).toHaveCount(0);
      await page.getByRole('button', { name: '12:00', exact: true }).click();
      await expect(page.getByRole('group', { name: `${field}: valitse tunti` })).toHaveCount(0);
      await expectInside('minutes');
      await page.getByRole('button', { name: '12:45', exact: true }).click();
      await expect(panel).toHaveCount(0);
      await expect(toggle).toContainText('12:45');
      await expect(toggle).toBeFocused();

      await toggle.click();
      await page.keyboard.press('Escape');
      await expect(panel).toHaveCount(0);
      await expect(toggle).toBeFocused();
    }
  }
});

test('desktop visit creation uses the same two steps inside the form', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await page.goto('/luo-kaynti');
  const toggle = page.getByRole('button', { name: /Alkamisaika/ });
  await expect(page.locator('.visit-time__panel:visible')).toHaveCSS('position', 'static');
  await page.getByRole('button', { name: '08:00', exact: true }).click();
  const minutes = page.getByRole('group', { name: 'Alkamisaika: valitse minuutit' });
  await expect(minutes.getByRole('button')).toHaveText(['08:00', '08:15', '08:30', '08:45']);
  await page.getByRole('button', { name: 'Takaisin tunteihin' }).click();
  await page.getByRole('button', { name: '12:00', exact: true }).click();
  await page.getByRole('button', { name: '12:15', exact: true }).click();
  await expect(toggle).toContainText('12:15');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toBeFocused();

  // GUI-08: the shared choices follow both times, so Tab passes the end before the typed time.
  await toggle.press('Enter');
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: /Päättymisaika/ })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Kirjoita aika: Alkamisaika')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toBeFocused();
});

test('the bar shows visible focus and opens its destination from the keyboard', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/etusivu');
  // Every action of the bar is implemented since Luo matka was removed.
  const bar = page.locator('.bottom-nav');
  await expect(bar.getByRole('button')).toHaveText(['Luo käynti', 'Käynnit', 'Raportit']);
  const visits = bar.getByRole('button', { name: 'Käynnit' });
  await visits.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  const outline = await visits.evaluate((element) => window.getComputedStyle(element).outlineStyle);
  expect(outline).toBe('solid');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/kaynnit$/);
});

test('the desktop layout has no bottom navigation and keeps its controls', async ({ page }) => {
  for (const width of [1024, 1440]) {
    await page.setViewportSize({ width, height: 1024 });
    await page.goto('/etusivu');
    await expect(page.locator('.bottom-nav')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Luo matka' })).toHaveCount(0);
    await expect(page.getByLabel('Päänavigaatio').getByRole('button', { name: 'Luo käynti' })).toBeVisible();
    await page.goto('/luo-kaynti');
    await expect(page.getByRole('button', { name: /Alkamisaika/ })).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByRole('textbox', { name: 'Muistiinpanot' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Muistiinpanot' })).toHaveCount(0);
  }
});

test('capture compact screenshots', async ({ page }) => {
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'compact');

  async function capture(name: string) {
    await page.evaluate(async () => {
      await document.fonts.ready;
      for (const image of Array.from(document.images)) {
        await image.decode().catch(() => undefined);
      }
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled' });
  }

  // Without smooth scrolling the pictures show the final position.
  await page.emulateMedia({ reducedMotion: 'reduce' });

  for (const viewport of viewports) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await page.goto('/kirjaudu');
    await capture(`login-${size}`);
    await page.goto('/etusivu');
    await capture(`home-${size}`);
    await page.goto('/luo-kaynti');
    await expect(page.getByRole('form', { name: 'Pikamerkintä' })).toBeVisible();
    await capture(`quick-${size}`);
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await capture(`quick-service-${size}`);
    await page.getByRole('button', { name: /Alkamisaika/ }).click();
    await capture(`quick-hours-${size}`);
    await page.getByRole('button', { name: '12:00', exact: true }).click();
    await capture(`quick-minutes-${size}`);
    await page.getByRole('button', { name: '12:15', exact: true }).click();
    await page.getByRole('button', { name: /Päättymisaika/ }).click();
    await capture(`quick-end-hours-${size}`);
  }
});
