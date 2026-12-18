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

async function expectNoHorizontalOverflow(page: Page) {
  const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(hasOverflow).toBe(false);
}

async function waitForFonts(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    const images = Array.from(document.images);
    for (const image of images) {
      if (!image.complete) {
        await new Promise<void>((resolve) => {
          image.addEventListener('load', () => resolve(), { once: true });
          image.addEventListener('error', () => resolve(), { once: true });
        });
      }
      await image.decode().catch(() => undefined);
    }
  });
}

function getScreenshotDirectory(): string {
  const projectRoot = path.resolve(test.info().project.testDir, '..', '..');
  const configured = process.env.GUI_SCREENSHOT_DIR || 'test-results/screenshots';
  const directory = path.resolve(projectRoot, configured);
  const relative = path.relative(projectRoot, directory);
  if (relative.startsWith('..') || path.isAbsolute(relative)) {
    throw new Error('GUI_SCREENSHOT_DIR must point inside the frontend project directory.');
  }

  return directory;
}

async function captureScreenshot(page: Page, filename: string, fullPage = false) {
  await page.screenshot({
    path: path.join(getScreenshotDirectory(), filename),
    fullPage,
    animations: 'disabled',
  });
}

test('login and home have no horizontal overflow at required viewports', async ({ page }) => {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    await page.goto('/kirjaudu');
    await expectNoHorizontalOverflow(page);
    await expect(page.getByLabel('Sähköposti tai käyttäjätunnus')).toBeVisible();

    await page.goto('/etusivu');
    await expectNoHorizontalOverflow(page);
    await expect(page.getByRole('button', { name: 'Luo käynti' })).toBeVisible();

    // The upcoming visits show on every size; on a wide screen beside the week summary, as on
    // the laptop screen of the public home page.
    await expect(page.getByRole('heading', { name: 'Tulevat käynnit' })).toBeVisible();
    if (viewport.width >= 1024) {
      await expect(page.locator('.today-tile')).toHaveCount(3);
      if (viewport.width === 1440) {
        const summaryBox = await page.locator('.home-page__daily-summaries').boundingBox();
        expect(summaryBox).not.toBeNull();
        if (summaryBox) {
          expect(summaryBox.y + summaryBox.height).toBeLessThanOrEqual(viewport.height);
        }
      }
    }

    if (viewport.width <= 767) {
      await expect(page.getByRole('heading', { name: 'Viikon yhteenveto' })).toBeVisible();
      await expect(page.locator('.home-page__bottom-decorations')).toBeVisible();
      const swoopBox = await page.locator('.mobile-home-heading .brand-logo__swoop').boundingBox();
      expect(swoopBox).not.toBeNull();
      expect(swoopBox?.height).toBeLessThanOrEqual(20);
    }
  }
});

test('keyboard navigation exposes visible focus and password visibility control', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await page.goto('/kirjaudu');

  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Siirry sisältöön' })).toBeFocused();

  const password = page.getByLabel('Salasana', { exact: true });
  const toggle = page.getByRole('button', { name: 'Näytä salasana' });
  await password.focus();
  await page.keyboard.press('Tab');
  await expect(toggle).toBeFocused();

  const focusOutline = await toggle.evaluate((element) => {
    const style = window.getComputedStyle(element);
    return `${style.outlineStyle} ${style.outlineWidth}`;
  });
  expect(focusOutline).not.toContain('none');
  expect(focusOutline).not.toContain('0px');

  await page.keyboard.press('Enter');
  await expect(password).toHaveAttribute('type', 'text');
  await expect(page.getByRole('button', { name: 'Piilota salasana' })).toBeFocused();
});

test('mobile drawer supports Escape and restores trigger focus', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/etusivu');
  const trigger = page.getByRole('button', { name: 'Avaa valikko' });

  await trigger.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Päävalikko' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Sulje valikko' })).toBeFocused();
  await page.keyboard.press('Escape');

  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(trigger).toBeFocused();
});

test('unavailable actions provide visible Finnish feedback', async ({ page }) => {
  await page.goto('/etusivu');
  // Luo matka was removed (trips are kept in Reitit); Asetukset is still to come.
  await expect(page.getByRole('button', { name: 'Luo matka' })).toHaveCount(0);
  await page.getByRole('navigation', { name: 'Asetukset ja uloskirjautuminen' }).getByRole('button', { name: 'Asetukset' }).click();
  await expect(page.getByRole('status')).toContainText(
    "Toiminto 'Asetukset' otetaan käyttöön seuraavassa kehitysvaiheessa.",
  );
  // The feedback is brought into view, also on a phone where the menu offers the action.
  await expect(page.getByRole('status')).toBeInViewport();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/etusivu');
  await page.getByRole('button', { name: 'Avaa valikko' }).click();
  await page.getByRole('dialog', { name: 'Päävalikko' }).getByRole('button', { name: 'Asetukset' }).click();
  await expect(page.getByRole('status')).toContainText("Toiminto 'Asetukset' otetaan käyttöön");
  await expect(page.getByRole('status')).toBeInViewport();
});

test('capture approved desktop and mobile views', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1024 });
  await page.goto('/kirjaudu');
  await waitForFonts(page);
  await captureScreenshot(page, 'desktop-login.png');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/kirjaudu');
  await waitForFonts(page);
  await captureScreenshot(page, 'mobile-login.png');

  await page.setViewportSize({ width: 1440, height: 1024 });
  await page.goto('/etusivu');
  await waitForFonts(page);
  await captureScreenshot(page, 'desktop-home.png');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/etusivu');
  await waitForFonts(page);
  await captureScreenshot(page, 'mobile-home.png', true);

  await page.getByRole('button', { name: 'Avaa valikko' }).click();
  await expect(page.getByRole('dialog', { name: 'Päävalikko' })).toBeVisible();
  await captureScreenshot(page, 'mobile-home-menu.png');
});
