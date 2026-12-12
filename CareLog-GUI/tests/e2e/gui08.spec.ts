import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-08: one shared set of time choices for the start and the end, the client, the service and
// the price on one row, no hint in the note box, larger desktop controls, and the save button on
// the first screen of a phone, in quick entry and the detailed view.

test.use({ locale: 'fi-FI', timezoneId: 'Europe/Helsinki' });

// 12:30 on Tuesday 8 December 2026 in Helsinki. The preview visits are placed relative to it.
const NOW = new Date('2026-12-08T10:30:00Z');

type PlanMode = 'Pikamerkintä' | 'Laajanäkymä';
const planModes: PlanMode[] = ['Pikamerkintä', 'Laajanäkymä'];
const desktopViewports = [
  { width: 1440, height: 1024 },
  { width: 1280, height: 800 },
  { width: 1024, height: 768 },
];
const phoneViewports = [
  { width: 320, height: 568 },
  { width: 360, height: 640 },
  { width: 375, height: 667 },
  { width: 390, height: 844 },
  { width: 412, height: 915 },
  { width: 430, height: 932 },
];

type Box = { x: number; y: number; width: number; height: number };

async function box(locator: Locator): Promise<Box> {
  const result = await locator.boundingBox();
  if (!result) {
    throw new Error('Element is not rendered.');
  }
  return result;
}

function form(page: Page, mode: string) {
  return page.getByRole('form', { name: mode });
}

async function openMode(page: Page, mode: string) {
  await page.clock.setFixedTime(NOW);
  await page.goto('/luo-kaynti');
  await page.locator('.visit-modes').getByRole('button', { name: mode }).click();
  await expect(form(page, mode)).toBeVisible();
  await page.evaluate(async () => {
    await document.fonts.ready;
  });
}

function startToggle(page: Page, mode: string) {
  return form(page, mode).getByRole('button', { name: /Alkamisaika/ });
}

function endToggle(page: Page, mode: string) {
  return form(page, mode).getByRole('button', { name: /Päättymisaika/ });
}

function sharedPanel(page: Page, mode: string) {
  return form(page, mode).locator('#visit-times-panel');
}

async function chooseClientAndService(page: Page) {
  await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
  await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
}

function near(actual: number, expected: number, label: string) {
  expect(Math.abs(actual - expected), label).toBeLessThan(1);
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

async function expectTargets(page: Page, selector: string, minimum: number, label: string) {
  for (const control of await page.locator(selector).all()) {
    const size = await box(control);
    const name = await control.evaluate((element) => element.outerHTML.slice(0, 60));
    expect(size.height, `${label} ${name}`).toBeGreaterThanOrEqual(minimum);
    expect(size.width, `${label} ${name}`).toBeGreaterThanOrEqual(minimum);
  }
}

/** The time being chosen is marked on its field, by the pointer and by the name in the choices. */
async function expectTarget(page: Page, mode: string, target: 'start' | 'end', label: string) {
  const fields = { start: startToggle(page, mode), end: endToggle(page, mode) };
  const names = { start: 'Alkamisaika', end: 'Päättymisaika' };
  for (const which of ['start', 'end'] as const) {
    const isTarget = which === target;
    const field = fields[which];
    await expect(field, `${label} ${which}`).toHaveAttribute('aria-expanded', String(isTarget));
    // Retrying assertions: with reduced motion the colours still change through a 0.01 ms
    // transition, so a single read can return the previous colour.
    const gold = 'rgb(229, 169, 23)';
    if (isTarget) {
      // The gold of a chosen day (visit-choice), two pixels wide, and a pointer below it.
      await expect(field, `${label} ${which} border`).toHaveCSS('border-top-color', gold);
      await expect(field, `${label} ${which} border width`).toHaveCSS('box-shadow', /rgb\(229, 169, 23\)/);
    } else {
      await expect(field, `${label} ${which} border`).not.toHaveCSS('border-top-color', gold);
    }
    const pointer = await field.evaluate((element) => {
      const head = element.parentElement as HTMLElement;
      return window.getComputedStyle(head, '::after').content;
    });
    if (isTarget) {
      expect(pointer, `${label} ${which} pointer`).not.toBe('none');
    } else {
      expect(pointer, `${label} ${which} pointer`).toBe('none');
    }
  }
  const panel = sharedPanel(page, mode);
  await expect(panel.locator('.visit-times__target'), label).toHaveText(names[target]);
  await expect(panel.getByRole('group', { name: new RegExp(`^${names[target]}: valitse`) }), label).toBeVisible();
}

test('the start and the end share one set of choices below them on a wide screen', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of desktopViewports) {
    await page.setViewportSize(viewport);
    for (const mode of planModes) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await openMode(page, mode);
      const plan = form(page, mode);
      const start = startToggle(page, mode);
      const end = endToggle(page, mode);
      const panel = sharedPanel(page, mode);

      // Only one set of choices exists, open for the start by default.
      await expect(plan.locator('.visit-time__panel'), label).toHaveCount(1);
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await expect(start).toHaveAttribute('aria-controls', 'visit-times-panel');
      await expect(end).toHaveAttribute('aria-controls', 'visit-times-panel');
      await expectTarget(page, mode, 'start', `${label} default`);
      await expect(panel).toHaveCSS('position', 'static');

      // The days on one side; the start and the end above the choices beside them.
      const days = await box(plan.getByRole('group', { name: 'Päivä' }));
      const startBox = await box(start);
      const endBox = await box(end);
      const place = await box(panel);
      near(startBox.y, days.y, `${label} start top`);
      near(endBox.y, days.y, `${label} end top`);
      expect(startBox.x, label).toBeGreaterThan(days.x + days.width);
      expect(endBox.x, label).toBeGreaterThan(startBox.x + startBox.width);
      expect(place.y, `${label} choices below the times`).toBeGreaterThan(startBox.y + startBox.height);
      near(place.x, startBox.x, `${label} choices left edge`);
      // The choices reach the right edge of the form: below the end, and in the detailed view
      // from 1280px below Kesto and Tulos beside it as well (gui07.spec.ts).
      const content = await box(plan);
      near(place.x + place.width, content.x + content.width, `${label} choices right edge`);
      expect(place.x + place.width, label).toBeGreaterThanOrEqual(endBox.x + endBox.width - 0.5);
      const note = await box(plan.getByRole('textbox', { name: 'Muistiinpanot' }));
      expect(note.y, `${label} note below`).toBeGreaterThan(Math.max(days.y + days.height, place.y + place.height));
      near(note.x, content.x, `${label} note left edge`);
      near(note.x + note.width, content.x + content.width, `${label} note right edge`);
      await expectNoHorizontalOverflow(page, `${label} default`);

      // Larger controls, grid buttons and gaps: every control at least 56 px, the hours 12 px apart.
      await expectTargets(page, '.visit-planning button:visible, .visit-planning .visit-control:visible', 55.5, label);
      const hours = await panel.locator('.visit-time__hour').all();
      const first = await box(hours[0]);
      const second = await box(hours[1]);
      expect(second.x - (first.x + first.width), `${label} hour gap`).toBeGreaterThanOrEqual(11.5);
      expect(first.width, `${label} hour width`).toBeGreaterThanOrEqual(60);

      // The end takes the same choices in the same place.
      await end.click();
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await expectTarget(page, mode, 'end', `${label} end`);
      const endPlace = await box(panel);
      near(endPlace.x, place.x, `${label} end place x`);
      near(endPlace.y, place.y, `${label} end place y`);
      near(endPlace.width, place.width, `${label} end place width`);
      near(endPlace.height, place.height, `${label} end place height`);

      // The minutes take the place of the hours; the choices close after them.
      const noteBefore = await box(plan.getByRole('textbox', { name: 'Muistiinpanot' }));
      await panel.getByRole('button', { name: '14:00', exact: true }).click();
      const minutes = panel.getByRole('group', { name: 'Päättymisaika: valitse minuutit' });
      await expect(minutes.getByRole('button')).toHaveText(['14:00', '14:15', '14:30', '14:45']);
      near((await box(panel)).height, place.height, `${label} minutes height`);
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await minutes.getByRole('button', { name: '14:30', exact: true }).click();
      await expect(end).toContainText('14:30');
      await expect(start).toContainText('09:00');
      await expect(panel).toBeHidden();
      await expect(end).toBeFocused();
      // From 1200 px the days are exactly as tall as the times with their choices: nothing moves
      // when the choices close. Below it the choices need a second row (reported).
      const jump = noteBefore.y - (await box(plan.getByRole('textbox', { name: 'Muistiinpanot' }))).y;
      console.log(`${label}: the note moves ${Math.round(jump)} px when the choices close`);
      if (viewport.width >= 1200) {
        near(jump, 0, `${label} no jump`);
      }

      // A typed start is tidied when left.
      await start.click();
      await expectTarget(page, mode, 'start', `${label} start again`);
      await page.getByLabel('Kirjoita aika: Alkamisaika').fill('745');
      await page.keyboard.press('Tab');
      await expect(start).toContainText('07:45');
      await page.keyboard.press('Escape');
      await expect(panel).toBeHidden();
      await expect(start).toBeFocused();
    }
  }
});

test('the completion keeps its own time fields and sizes on a wide screen', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await openMode(page, 'Merkitse toteutuneeksi');
  const completion = form(page, 'Merkitse toteutuneeksi');
  await completion.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
  await expect(completion.locator('.visit-times')).toHaveCount(0);
  const start = startToggle(page, 'Merkitse toteutuneeksi');
  const end = endToggle(page, 'Merkitse toteutuneeksi');
  expect(await start.getAttribute('aria-controls')).not.toBe(await end.getAttribute('aria-controls'));
  // GUI-R01: every desktop form control has the shared desktop control height.
  expect((await box(start)).height).toBe(56);
  await expect(completion.getByRole('textbox', { name: 'Muistiinpanot' })).toHaveCSS('font-size', '18px');
  await expect(completion.getByRole('textbox', { name: 'Muistiinpanot' })).toHaveAttribute(
    'placeholder',
    'Kirjaa lyhyesti, mitä tehtiin, ostokset, asiat tai havainnot…',
  );
});

test('the client, the service and the price share one aligned row on a wide screen', async ({ page }) => {
  for (const viewport of desktopViewports) {
    await page.setViewportSize(viewport);
    for (const mode of planModes) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await openMode(page, mode);
      const plan = form(page, mode);

      async function row() {
        return {
          labels: [
            await box(plan.getByRole('heading', { name: 'Asiakas', exact: true })),
            await box(plan.getByRole('heading', { name: 'Palvelu', exact: true })),
            await box(plan.locator('label[for="visit-price"]')),
          ],
          fields: [
            await box(plan.getByLabel('Asiakas', { exact: true })),
            await box(plan.getByLabel('Palvelu', { exact: true })),
            await box(plan.getByLabel('Hinta €/h')),
          ],
        };
      }

      function expectAligned(parts: Awaited<ReturnType<typeof row>>, state: string) {
        for (let index = 1; index < 3; index += 1) {
          near(parts.labels[index].y, parts.labels[0].y, `${state} label ${index} top`);
          near(parts.labels[index].height, parts.labels[0].height, `${state} label ${index} height`);
          near(parts.fields[index].y, parts.fields[0].y, `${state} field ${index} top`);
          near(parts.fields[index].height, parts.fields[0].height, `${state} field ${index} height`);
          expect(parts.fields[index].x, `${state} order`).toBeGreaterThan(parts.fields[index - 1].x + parts.fields[index - 1].width);
          // Each name stands right above its own field.
          near(parts.labels[index].x, parts.fields[index].x, `${state} label ${index} left edge`);
        }
        near(parts.labels[0].x, parts.fields[0].x, `${state} label 0 left edge`);
        expect(parts.fields[0].height, `${state} field height`).toBeGreaterThanOrEqual(55.5);
      }

      // Before a service the price keeps its place, unusable and empty.
      const price = plan.getByLabel('Hinta €/h');
      await expect(price).toBeVisible();
      await expect(price).toBeDisabled();
      await expect(price).toHaveValue('');
      const before = await row();
      expectAligned(before, `${label} before`);
      const content = await box(plan);
      near(before.fields[2].x + before.fields[2].width, content.x + content.width, `${label} row right edge`);

      // A chosen service fills the price; nothing on the row moves.
      await chooseClientAndService(page);
      await expect(price).toBeEnabled();
      await expect(price).toHaveValue('32,00');
      const after = await row();
      expectAligned(after, `${label} after`);
      for (let index = 0; index < 3; index += 1) {
        near(after.fields[index].x, before.fields[index].x, `${label} field ${index} stays`);
        near(after.fields[index].y, before.fields[index].y, `${label} field ${index} stays`);
        near(after.fields[index].width, before.fields[index].width, `${label} field ${index} stays`);
      }
      await expectNoHorizontalOverflow(page, label);

      // A price in error keeps the height of the fields beside it.
      await price.fill('abc');
      await plan.getByRole('button', { name: 'Tallenna käynti' }).click();
      await expect(price).toHaveAttribute('aria-invalid', 'true');
      // The error moves focus, which may scroll the page, so the row is measured at one moment.
      await expect(price).toBeFocused();
      const invalid = await page.evaluate(() => {
        const result: { y: number; height: number }[] = [];
        for (const id of ['visit-client', 'visit-service', 'visit-price']) {
          const rect = (document.getElementById(id) as HTMLElement).getBoundingClientRect();
          result.push({ y: rect.y, height: rect.height });
        }
        return result;
      });
      for (let index = 1; index < 3; index += 1) {
        near(invalid[index].y, invalid[0].y, `${label} error field ${index} top`);
        near(invalid[index].height, invalid[0].height, `${label} error field ${index} height`);
      }
    }
  }
});

test('the note box has no hint text but keeps its heading and name', async ({ page }) => {
  for (const viewport of [{ width: 1440, height: 1024 }, { width: 390, height: 844 }]) {
    await page.setViewportSize(viewport);
    for (const mode of planModes) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await openMode(page, mode);
      const plan = form(page, mode);
      if (viewport.width < 1024) {
        await plan.getByRole('button', { name: /Muistiinpanot/ }).click();
      } else {
        await expect(plan.getByRole('heading', { name: 'Muistiinpanot' }), label).toBeVisible();
      }
      await expect(plan.getByRole('heading', { name: 'Muistiinpanot' }), label).toHaveCount(1);
      const note = plan.getByRole('textbox', { name: 'Muistiinpanot' });
      await expect(note, label).toBeVisible();
      await expect(note, label).not.toHaveAttribute('placeholder');
      await expect(plan.getByText('Kirjaa lyhyesti', { exact: false }), label).toHaveCount(0);
    }
  }
});

test('the save button is wholly on the first screen of every phone in both modes', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of phoneViewports) {
    await page.setViewportSize(viewport);
    let minimum = 47.5;
    if (viewport.width <= 320) {
      minimum = 43.5;
    }
    for (const mode of planModes) {
      for (const state of ['default', 'client and service']) {
        const label = `${mode} ${viewport.width}x${viewport.height} ${state}`;
        await openMode(page, mode);
        if (state !== 'default') {
          await chooseClientAndService(page);
        }
        await expect(page.getByRole('navigation', { name: 'Alanavigaatio' })).toHaveCount(0);
        const save = await box(form(page, mode).getByRole('button', { name: 'Tallenna käynti' }));
        const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
        console.log(`${label}: save bottom ${Math.round(save.y + save.height)}, screen ${viewport.height}, scrollable ${scrollable}`);
        expect(save.y, label).toBeGreaterThanOrEqual(0);
        expect(save.y + save.height, label).toBeLessThanOrEqual(viewport.height);
        expect(scrollable, label).toBeLessThanOrEqual(0);
        await expectNoHorizontalOverflow(page, label);
        await expectTargets(page, '.visit-page button:visible, .visit-page .visit-control:visible', minimum, label);
      }
    }
  }
});

/** The places of the parts at one moment, measured from the top of the page. */
async function pageBoxes(page: Page, selectors: string[]): Promise<Box[]> {
  return page.evaluate((list) => {
    const result: { x: number; y: number; width: number; height: number }[] = [];
    for (const selector of list) {
      const rect = (document.querySelector(selector) as HTMLElement).getBoundingClientRect();
      result.push({ x: rect.x, y: rect.y + window.scrollY, width: rect.width, height: rect.height });
    }
    return result;
  }, selectors);
}

/**
 * Tab from the first element through the form: the focus never goes back up the page. Focus may
 * scroll the page, so the places are measured from the top of the page.
 */
async function expectFocusDownTheScreen(page: Page, from: Locator, label: string) {
  await from.focus();
  const visited: string[] = [];
  let previous = await from.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    return { x: rect.x, y: rect.y + window.scrollY };
  });
  for (let step = 0; step < 12; step += 1) {
    await page.keyboard.press('Tab');
    const focused = await page.evaluate(() => {
      const element = document.activeElement as HTMLElement;
      const rect = element.getBoundingClientRect();
      return {
        name: element.id || element.textContent?.trim().slice(0, 20) || element.tagName,
        y: rect.y + window.scrollY,
        x: rect.x,
        inForm: Boolean(element.closest('.visit-form')),
        isSave: element.classList.contains('visit-form__save'),
      };
    });
    if (!focused.inForm) {
      break;
    }
    visited.push(focused.name);
    const sameRow = Math.abs(focused.y - previous.y) < 1;
    if (sameRow) {
      expect(focused.x, `${label} ${visited.join(' > ')} left to right`).toBeGreaterThan(previous.x);
    } else {
      expect(focused.y, `${label} ${visited.join(' > ')} down the screen`).toBeGreaterThan(previous.y);
    }
    previous = { x: focused.x, y: focused.y };
    if (focused.isSave) {
      break;
    }
  }
  expect(visited[visited.length - 1], `${label} reaches the save button`).toBe('Tallenna käynti');
}

test('the detailed view puts the closed options and note side by side on a phone, and opens each below its own button', async ({ page }) => {
  test.setTimeout(240000);
  for (const viewport of phoneViewports) {
    await page.setViewportSize(viewport);
    const label = `${viewport.width}x${viewport.height}`;
    await openMode(page, 'Laajanäkymä');
    const plan = form(page, 'Laajanäkymä');
    const options = plan.getByRole('button', { name: /Lisävalinnat/ });
    const note = plan.getByRole('button', { name: /Muistiinpanot/ });
    const textbox = plan.getByRole('textbox', { name: 'Muistiinpanot' });
    const optionsBox = await box(options);
    const noteBox = await box(note);
    near(optionsBox.y, noteBox.y, `${label} same row`);
    expect(noteBox.x, label).toBeGreaterThan(optionsBox.x + optionsBox.width);
    // Each name is shown whole, before the chevron of its row.
    for (const toggle of [options, note]) {
      const fits = await toggle.evaluate((element) => {
        const name = element.querySelector('span') as HTMLElement;
        const chevron = element.querySelector('svg:last-of-type') as SVGElement;
        return name.scrollWidth <= name.clientWidth + 1 && name.getBoundingClientRect().right <= chevron.getBoundingClientRect().left;
      });
      expect(fits, `${label} name fits`).toBe(true);
    }

    // An open note puts the two buttons one below the other; the box sits right below its own
    // button. Opening may scroll the page, so the parts are measured at one moment from the top
    // of the page.
    const parts = ['#visit-options-toggle', '.visit-plan__more .visit-note__toggle:not(.visit-disclosure)', '#visit-note'];
    await note.click();
    let [optionsNow, noteNow, noteField] = await pageBoxes(page, parts);
    expect(noteNow.y, `${label} note button below the options button`).toBeGreaterThan(optionsNow.y + optionsNow.height);
    near(noteNow.x, optionsNow.x, `${label} note button left edge`);
    near(noteNow.width, optionsNow.width, `${label} note button width`);
    expect(noteField.y, `${label} note box below its button`).toBeGreaterThan(noteNow.y + noteNow.height);
    expect(noteField.y - (noteNow.y + noteNow.height), `${label} note box right below its button`).toBeLessThanOrEqual(12);
    near(noteField.x, noteNow.x, `${label} note box left edge`);
    near(noteField.x + noteField.width, noteNow.x + noteNow.width, `${label} note box right edge`);
    await textbox.fill('Synteettinen muistiinpano');
    await expect(note).toContainText('Lisätty');

    // Both open: the options button, its fields, then the note button and its box, down the page.
    await options.click();
    const open = await pageBoxes(page, [parts[0], '#visit-priority', '#visit-description', parts[1], parts[2]]);
    optionsNow = open[0];
    const priority = open[1];
    const description = open[2];
    noteNow = open[3];
    noteField = open[4];
    expect(priority.y, `${label} options right below their button`).toBeGreaterThan(optionsNow.y + optionsNow.height);
    expect(description.y, label).toBeGreaterThan(priority.y + priority.height);
    expect(noteNow.y, `${label} note button after the options`).toBeGreaterThan(description.y + description.height);
    expect(noteField.y - (noteNow.y + noteNow.height), `${label} note box right below its button`).toBeLessThanOrEqual(12);
    await expectFocusDownTheScreen(page, options, `${label} both open`);
    await expectNoHorizontalOverflow(page, label);

    // Only the options open: the keyboard goes down the screen as well.
    await note.click();
    await expectFocusDownTheScreen(page, options, `${label} options open`);

    // Both closed again: side by side, the filled note marked on the top edge of its button.
    await options.click();
    [optionsNow, noteNow] = await pageBoxes(page, [parts[0], parts[1]]);
    near(optionsNow.y, noteNow.y, `${label} side by side again`);
    near(noteNow.height, noteBox.height, `${label} filled note keeps its height`);
    await expect(note).toContainText('Lisätty');
    await expectFocusDownTheScreen(page, options, `${label} closed`);
  }
});

test('the start and the end stay one below the other on a tablet with one set of choices below them', async ({ page }) => {
  for (const viewport of [{ width: 768, height: 1024 }, { width: 1023, height: 900 }]) {
    await page.setViewportSize(viewport);
    for (const mode of planModes) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await openMode(page, mode);
      const plan = form(page, mode);
      const start = startToggle(page, mode);
      const end = endToggle(page, mode);
      const startBox = await box(start);
      const endBox = await box(end);
      const section = await box(plan.locator('.form-section--time'));
      // As before GUI-08: the whole width, 52 px tall, 12 px apart.
      near(startBox.x, section.x, `${label} start left edge`);
      near(startBox.width, section.width, `${label} start width`);
      near(endBox.x, startBox.x, `${label} end left edge`);
      near(endBox.width, startBox.width, `${label} end width`);
      near(startBox.height, 52, `${label} start height`);
      near(endBox.y - (startBox.y + startBox.height), 12, `${label} gap`);

      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await start.click();
      await expectTargetName(page, mode, 'Alkamisaika', label);
      // The choices open below both times, or above both where the screen has no room below.
      const panel = await box(sharedPanel(page, mode));
      const below = panel.y >= endBox.y + endBox.height;
      const above = panel.y + panel.height <= startBox.y;
      expect(below || above, `${label} choices outside both times`).toBe(true);
      await end.click();
      await expectTargetName(page, mode, 'Päättymisaika', label);
      near((await box(sharedPanel(page, mode))).y, panel.y, `${label} same place for the end`);
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await expectNoHorizontalOverflow(page, label);
    }
  }
});

async function expectTargetName(page: Page, mode: string, name: string, label: string) {
  const panel = sharedPanel(page, mode);
  await expect(panel, label).toBeVisible();
  await expect(panel.locator('.visit-times__target'), label).toHaveText(name);
  await expect(panel.getByRole('group', { name: `${name}: valitse tunti` }), label).toBeVisible();
}

test('the start and the end share one drop-down on a phone', async ({ page }) => {
  test.setTimeout(240000);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const viewport of phoneViewports) {
    await page.setViewportSize(viewport);
    for (const mode of planModes) {
      const label = `${mode} ${viewport.width}x${viewport.height}`;
      await openMode(page, mode);
      const plan = form(page, mode);
      const start = startToggle(page, mode);
      const end = endToggle(page, mode);
      const panel = sharedPanel(page, mode);
      const formHeight = (await box(plan)).height;
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await expect(panel, label).toBeHidden();

      await start.click();
      await expectTarget(page, mode, 'start', `${label} start`);
      const header = await box(page.locator('.mobile-header'));
      const startPlace = await box(panel);
      expect(startPlace.y, label).toBeGreaterThanOrEqual(header.y + header.height - 0.5);
      expect(startPlace.y + startPlace.height, label).toBeLessThanOrEqual(viewport.height + 0.5);
      near((await box(plan)).height, formHeight, `${label} the form keeps its height`);
      // Both times stay visible over the open choices, so the end can take them over.
      await expect(end).toBeInViewport({ ratio: 1 });

      await end.click();
      await expect(plan.locator('.visit-time__hours'), label).toHaveCount(1);
      await expectTarget(page, mode, 'end', `${label} end`);
      const endPlace = await box(panel);
      near(endPlace.y, startPlace.y, `${label} same place`);
      await expect(page.locator('.visit-time__panel:visible'), label).toHaveCount(1);
      await panel.getByRole('button', { name: '12:00', exact: true }).click();
      await expect(panel.getByRole('group', { name: 'Päättymisaika: valitse minuutit' })).toBeVisible();
      const hidden = await panel.evaluate((element) => element.scrollHeight - element.clientHeight);
      expect(hidden, `${label} nothing to scroll inside`).toBeLessThanOrEqual(1);
      await panel.getByRole('button', { name: '12:45', exact: true }).click();
      await expect(end).toContainText('12:45');
      await expect(start).toContainText('09:00');
      await expect(panel).toBeHidden();
      await expect(end).toBeFocused();

      // The typed start, confirmed with Enter.
      await start.click();
      await page.getByLabel('Kirjoita aika: Alkamisaika').fill('815');
      await page.keyboard.press('Enter');
      await expect(start).toContainText('08:15');
      await expect(panel).toBeHidden();
      await expect(page.getByRole('heading', { name: 'Käynti tallennettu' })).toHaveCount(0);
    }
  }
});

test('capture GUI-08 screenshots', async ({ page }) => {
  test.setTimeout(300000);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui08');

  async function capture(name: string) {
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled' });
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });
  for (const mode of planModes) {
    let name = 'quick';
    if (mode === 'Laajanäkymä') {
      name = 'detailed';
    }

    for (const viewport of [{ width: 1440, height: 1024 }, { width: 1280, height: 800 }]) {
      const size = `${viewport.width}x${viewport.height}`;
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      await capture(`${name}-${size}-default`);
      await chooseClientAndService(page);
      await startToggle(page, mode).click();
      await capture(`${name}-${size}-selected`);
      await startToggle(page, mode).click();
      await capture(`${name}-${size}-choosing-start`);
      await endToggle(page, mode).click();
      await capture(`${name}-${size}-choosing-end`);
      await sharedPanel(page, mode).getByRole('button', { name: '11:00', exact: true }).click();
      await capture(`${name}-${size}-minutes`);
    }

    for (const viewport of [{ width: 390, height: 844 }, { width: 320, height: 568 }]) {
      const size = `${viewport.width}x${viewport.height}`;
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      await capture(`${name}-${size}-default`);
      await startToggle(page, mode).click();
      await capture(`${name}-${size}-choosing-start`);
      await endToggle(page, mode).click();
      await capture(`${name}-${size}-choosing-end`);
      if (mode === 'Laajanäkymä') {
        await page.keyboard.press('Escape');
        await form(page, mode).getByRole('button', { name: /Lisävalinnat/ }).click();
        await form(page, mode).getByRole('button', { name: /Muistiinpanot/ }).click();
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        await page.screenshot({ path: path.join(directory, `${name}-${size}-options-and-note.png`), fullPage: true });
      }
    }
  }
});
