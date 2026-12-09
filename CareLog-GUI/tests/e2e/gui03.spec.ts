import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

const viewports = [
  { width: 360, height: 844 },
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
  { width: 1024, height: 1024 },
  { width: 1440, height: 1024 },
  { width: 1920, height: 1080 },
];

async function openVisitView(page: Page) {
  await page.goto('/etusivu');
  await page.getByRole('button', { name: 'Luo käynti' }).click();
  await expect(page.getByRole('form', { name: 'Pikamerkintä' })).toBeVisible();
}

async function waitForArtwork(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    for (const image of Array.from(document.images)) {
      await image.decode().catch(() => undefined);
    }
  });
}

test('visit view has no horizontal overflow and large enough controls', async ({ page }) => {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    await openVisitView(page);
    await page.getByRole('button', { name: 'Muu päivä' }).click();
    await page.getByLabel('Palvelu', { exact: true }).selectOption('1');
    await page.getByRole('button', { name: /Päättymisaika/ }).click();

    const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(hasOverflow, `overflow at ${viewport.width}`).toBe(false);

    const controls = page.locator('.visit-page button:visible, .visit-control:visible');
    for (const control of await controls.all()) {
      const box = await control.boundingBox();
      expect(box?.height, `height at ${viewport.width}`).toBeGreaterThanOrEqual(47.5);
      expect(box?.width, `width at ${viewport.width}`).toBeGreaterThanOrEqual(47.5);
    }
  }
});

test('the save action is visible without scrolling on the desktop reference size', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await openVisitView(page);

  const box = await page.getByRole('button', { name: 'Tallenna käynti' }).boundingBox();
  expect(box).not.toBeNull();
  expect((box?.y ?? 0) + (box?.height ?? 0)).toBeLessThanOrEqual(1024);
});

test('a visit can be saved with the keyboard alone', async ({ page }) => {
  await openVisitView(page);

  await page.getByRole('button', { name: 'Tallenna käynti' }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('Asiakas', { exact: true })).toBeFocused();

  await page.keyboard.press('E');
  await page.getByLabel('Palvelu', { exact: true }).focus();
  await page.keyboard.press('A');
  await page.getByRole('button', { name: 'Huomenna' }).focus();
  await page.keyboard.press('Enter');
  await page.getByLabel('Kirjoita aika: Alkamisaika').fill('730');
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Kirjoita aika: Alkamisaika')).toHaveValue('07:30');

  await page.getByRole('button', { name: 'Tallenna käynti' }).focus();
  const outline = await page
    .getByRole('button', { name: 'Tallenna käynti' })
    .evaluate((element) => window.getComputedStyle(element).outlineStyle);
  expect(outline).not.toBe('none');
  await page.keyboard.press('Enter');

  await expect(page.getByRole('heading', { name: 'Käynti tallennettu' })).toBeFocused();
  await expect(page.getByRole('status')).toContainText('tietoja ei tallennettu palvelimelle');
});

test('mobile drawer works on the visit view', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openVisitView(page);

  await page.getByRole('button', { name: 'Avaa valikko' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Etusivu' }).click();

  await expect(page).toHaveURL(/\/etusivu$/);
});

test('capture the quick entry view', async ({ page }) => {
  const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots');
  const sizes = [
    { name: 'desktop', width: 1440, height: 1024 },
    { name: 'mobile', width: 390, height: 844 },
  ];
  for (const size of sizes) {
    await page.setViewportSize({ width: size.width, height: size.height });
    await openVisitView(page);
    await waitForArtwork(page);
    await page.screenshot({
      path: path.join(directory, `${size.name}-visit-quick.png`),
      fullPage: true,
      animations: 'disabled',
    });
  }
});
