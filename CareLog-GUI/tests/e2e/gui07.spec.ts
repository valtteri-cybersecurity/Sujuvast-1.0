import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

// GUI-07: Tulos beside Kesto, the parts of the detailed view above the note, and the completion
// layout. The row of the day, the times and their choices is replaced by GUI-08 (gui08.spec.ts).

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
  if (mode === 'Merkitse toteutuneeksi') {
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
  }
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

async function panelOf(toggle: Locator) {
  const panelId = await toggle.getAttribute('aria-controls');
  return toggle.page().locator(`#${panelId}`);
}

async function expectNoHorizontalOverflow(page: Page, label: string) {
  const overflowing = await page.evaluate(() => {
    const names: string[] = [];
    if (document.documentElement.scrollWidth > window.innerWidth) {
      names.push('document');
    }
    for (const element of Array.from(document.querySelectorAll('button, input, select, textarea, label'))) {
      const rect = element.getBoundingClientRect();
      if (rect.width > 1 && (rect.left < -0.5 || rect.right > window.innerWidth + 0.5)) {
        names.push(element.outerHTML.slice(0, 80));
      }
    }
    return names;
  });
  expect(overflowing, label).toEqual([]);
}

test('the detailed view keeps Kesto and Tulos with the times, and Kirjaa matka and Lisävalinnat together above the note', async ({ page }) => {
  for (const viewport of desktopViewports) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Laajanäkymä');
    const plan = form(page, 'Laajanäkymä');
    const summary = await box(plan.locator('.visit-summary'));
    const trip = await box(plan.locator('.visit-trip__row'));
    const options = await box(plan.getByRole('button', { name: /Lisävalinnat/ }));
    const note = await box(plan.getByRole('textbox', { name: 'Muistiinpanot' }));
    const start = await box(startToggle(page, 'Laajanäkymä'));
    const end = await box(endToggle(page, 'Laajanäkymä'));
    const heading = await box(plan.getByRole('heading', { name: 'Suunniteltu ajankohta' }));
    if (viewport.width >= 1280) {
      // Beside the two times, on their row, after the end.
      expect(summary.x, label).toBeGreaterThanOrEqual(end.x + end.width);
      expect(summary.y, label).toBeGreaterThanOrEqual(end.y - 1);
      expect(summary.y + summary.height, label).toBeLessThanOrEqual(end.y + end.height + 1);
    } else {
      // On the row of the day heading, at its end, above the times.
      expect(summary.y, label).toBeLessThan(heading.y + heading.height);
      expect(summary.y + summary.height, label).toBeLessThanOrEqual(start.y);
      expect(summary.x + summary.width, label).toBeLessThanOrEqual(end.x + end.width + 1);
    }
    // No row of its own: Kirjaa matka and Lisävalinnat follow the choices of the times directly.
    const panel = await box(plan.locator('#visit-times-panel'));
    expect(trip.y - (panel.y + panel.height), label).toBeLessThanOrEqual(20);
    expect(trip.y, label).toBeGreaterThan(summary.y + summary.height);
    expect(options.y, label).toBeGreaterThan(summary.y + summary.height);
    expect(note.y, label).toBeGreaterThan(Math.max(trip.y + trip.height, options.y + options.height));
    await expectNoHorizontalOverflow(page, label);
  }

  // A phone keeps Kesto and Tulos below the times.
  await page.setViewportSize({ width: 390, height: 844 });
  await openMode(page, 'Laajanäkymä');
  const plan = form(page, 'Laajanäkymä');
  const summary = await box(plan.locator('.visit-summary'));
  const end = await box(endToggle(page, 'Laajanäkymä'));
  expect(summary.y).toBeGreaterThan(end.y + end.height);
});

test('the completion view keeps its own layout', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await openMode(page, 'Merkitse toteutuneeksi');
  const completion = form(page, 'Merkitse toteutuneeksi');
  await expect(completion.locator('.visit-when')).toHaveCount(0);
  await completion.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
  // The day and the time side by side, the start above the end, the open choices below them.
  const startDay = await box(completion.getByLabel('Alkamispäivä'));
  const start = await box(startToggle(page, 'Merkitse toteutuneeksi'));
  const endDay = await box(completion.getByLabel('Päättymispäivä'));
  expect(Math.abs(startDay.y - start.y)).toBeLessThan(1);
  expect(endDay.y).toBeGreaterThan(start.y + start.height);
  await startToggle(page, 'Merkitse toteutuneeksi').click();
  const panel = await box(await panelOf(startToggle(page, 'Merkitse toteutuneeksi')));
  expect(panel.y).toBeGreaterThan(start.y + start.height);
  expect(Math.abs(panel.x - startDay.x)).toBeLessThan(1);
  await expect(completion.locator('.visit-summary')).toContainText('Tulos 32,00 €');
});

test('capture GUI-07 screenshots', async ({ page }) => {
  test.setTimeout(300000);
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui07');

  async function capture(name: string, fullPage = false) {
    if (fullPage) {
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    }
    await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
    await page.evaluate(async () => {
      await document.fonts.ready;
    });
    await page.screenshot({ path: path.join(directory, `${name}.png`), animations: 'disabled', fullPage });
  }

  await page.emulateMedia({ reducedMotion: 'reduce' });

  for (const mode of planModes) {
    let name = 'quick';
    if (mode === 'Laajanäkymä') {
      name = 'detailed';
    }

    // Desktop reference size: the default, then each open state with a client and a service chosen.
    const desktop = { width: 1440, height: 1024 };
    await page.setViewportSize(desktop);
    await openMode(page, mode);
    await capture(`${name}-1440x1024-default`);
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await expect(startToggle(page, mode)).toHaveAttribute('aria-expanded', 'true');
    await capture(`${name}-1440x1024-start-open`);
    await startToggle(page, mode).click();
    await endToggle(page, mode).click();
    await capture(`${name}-1440x1024-end-open`);
    const endPanel = await panelOf(endToggle(page, mode));
    await endPanel.getByRole('button', { name: '11:00', exact: true }).click();
    await capture(`${name}-1440x1024-minutes`);
    await endPanel.getByRole('button', { name: '11:30', exact: true }).click();
    if (mode === 'Laajanäkymä') {
      await expect(form(page, mode).locator('.visit-summary')).toContainText('Tulos 80,00 €');
      await capture('detailed-1440x1024-tulos', true);
    }

    // The narrower desktop sizes, with the start open.
    for (const viewport of [{ width: 1280, height: 800 }, { width: 1024, height: 768 }]) {
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      await capture(`${name}-${viewport.width}x${viewport.height}-default`, true);
    }

    // Phones keep their layout.
    for (const viewport of [{ width: 390, height: 844 }, { width: 320, height: 568 }]) {
      await page.setViewportSize(viewport);
      await openMode(page, mode);
      await capture(`${name}-${viewport.width}x${viewport.height}-default`);
    }
  }

  // Laajanäkymä on a phone with a Tulos value.
  await page.setViewportSize({ width: 390, height: 844 });
  await openMode(page, 'Laajanäkymä');
  await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
  await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
  await endToggle(page, 'Laajanäkymä').click();
  await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1130');
  await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
  await expect(form(page, 'Laajanäkymä').locator('.visit-summary')).toContainText('Tulos 80,00 €');
  await capture('detailed-390x844-tulos');

  // The completion with a Tulos value: the planned flow and the flow by hand.
  for (const viewport of [{ width: 1440, height: 1024 }, { width: 390, height: 844 }]) {
    const size = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    await openMode(page, 'Merkitse toteutuneeksi');
    if (viewport.width < 1024) {
      await page.locator('#complete-visit-toggle').click();
    }
    await page.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();
    await expect(form(page, 'Merkitse toteutuneeksi').locator('.visit-summary')).toContainText('Tulos 32,00 €');
    await capture(`complete-${size}-tulos`, true);

    await page.getByLabel('Täytä manuaalisesti').check();
    await page.getByLabel('Asiakas', { exact: true }).selectOption('1');
    await startToggle(page, 'Merkitse toteutuneeksi').click();
    await page.getByLabel('Kirjoita aika: Alkamisaika').fill('0900');
    await page.getByLabel('Kirjoita aika: Alkamisaika').press('Escape');
    await endToggle(page, 'Merkitse toteutuneeksi').click();
    await page.getByLabel('Kirjoita aika: Päättymisaika').fill('1030');
    await page.getByLabel('Kirjoita aika: Päättymisaika').press('Escape');
    await expect(form(page, 'Merkitse toteutuneeksi').locator('.visit-summary')).toContainText('Tulos 48,00 €');
    await capture(`complete-manual-${size}-tulos`, true);
  }
});
