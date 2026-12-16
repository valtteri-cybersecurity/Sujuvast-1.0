import path from 'node:path';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

// GUI-PUBLIC-01: the public home page on every screen size of the task.
const viewports = [
  { width: 1920, height: 1080 },
  { width: 1440, height: 900 },
  { width: 1280, height: 800 },
  { width: 768, height: 1024 },
  { width: 390, height: 844 },
  { width: 320, height: 568 },
];

const NARROW_LIMIT = 1100;

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

async function waitForAssets(page: Page) {
  await page.evaluate(async () => {
    await document.fonts.ready;
    for (const image of Array.from(document.images)) {
      await image.decode().catch(() => undefined);
    }
  });
}

/** True when the whole element is inside the first screen. */
async function inFirstScreen(page: Page, selector: string): Promise<boolean> {
  return page.locator(selector).first().evaluate((element) => {
    const box = element.getBoundingClientRect();
    return box.top >= 0 && box.left >= 0 && box.bottom <= window.innerHeight && box.right <= window.innerWidth;
  });
}

test.describe('GUI-PUBLIC-01 public home page', () => {
  test('makes no request to the API and sets no cookie', async ({ page }) => {
    const apiRequests: string[] = [];
    page.on('request', (request) => {
      if (new URL(request.url()).pathname.startsWith('/api/')) {
        apiRequests.push(request.url());
      }
    });
    await page.goto('/');
    await page.goto('/esittely');
    await page.goto('/tietosuoja');
    await page.waitForLoadState('networkidle');
    expect(apiRequests).toEqual([]);
    expect(await page.context().cookies()).toEqual([]);
  });

  test('navigates between the public pages and to the sign-in on a wide screen', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    const navigation = page.getByRole('navigation', { name: 'Sivuston valikko' });
    await expect(navigation.getByRole('link', { name: 'Etusivu' })).toHaveAttribute('aria-current', 'page');

    await navigation.getByRole('link', { name: 'Esittely' }).click();
    await expect(page).toHaveURL(/\/esittely$/);
    await expect(page.getByRole('heading', { level: 1, name: 'Näin Sujuvast helpottaa arkea' })).toBeVisible();

    await navigation.getByRole('link', { name: 'Tietosuoja' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Yksityisyytesi on tärkeä.' })).toBeVisible();

    await navigation.getByRole('link', { name: 'Etusivu' }).click();
    await page.getByRole('main').getByRole('link', { name: 'Kirjaudu sisään' }).click();
    await expect(page).toHaveURL(/\/kirjaudu$/);
    await expect(page.getByRole('heading', { name: 'Tervetuloa!' })).toBeVisible();
  });

  test('opens the menu of a narrow screen with large touch targets', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    const toggle = page.getByRole('button', { name: 'Valikko' });
    await expect(toggle).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Sivuston valikko' })).toBeHidden();

    await toggle.click();
    const navigation = page.getByRole('navigation', { name: 'Sivuston valikko' });
    await expect(navigation).toBeVisible();
    for (const name of ['Etusivu', 'Esittely', 'Tietosuoja', 'Kirjaudu sisään']) {
      const box = await navigation.getByRole('link', { name }).boundingBox();
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(48);
    }
    const toggleBox = await toggle.boundingBox();
    expect(toggleBox?.height ?? 0).toBeGreaterThanOrEqual(48);

    await navigation.getByRole('link', { name: 'Esittely' }).click();
    await expect(page).toHaveURL(/\/esittely$/);
    await expect(navigation).toBeHidden();
  });

  for (const viewport of viewports) {
    test(`fits ${viewport.width}×${viewport.height} and keeps the sign-in in view`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.goto('/');
      await waitForAssets(page);

      expect(await horizontalOverflow(page)).toBe(0);
      await expect(page.getByRole('heading', { level: 1, name: 'Sujuvast helpottaa työpäivän hallintaa' })).toBeVisible();
      const signIn = page.getByRole('main').getByRole('link', { name: 'Kirjaudu sisään' });
      await expect(signIn).toBeVisible();
      await expect(page.getByRole('main').getByRole('link', { name: 'Tutustu esittelyyn' })).toBeVisible();
      expect(await inFirstScreen(page, '.public-hero__title')).toBe(true);
      expect(await inFirstScreen(page, '.public-hero__actions .public-button--primary')).toBe(true);
      // Nothing covers the actions: the centre of each button is the button itself.
      const covered = await page.evaluate(() => {
        const names: string[] = [];
        for (const button of Array.from(document.querySelectorAll('.public-hero__actions .public-button'))) {
          const box = button.getBoundingClientRect();
          const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
          if (!top || !button.contains(top)) {
            names.push(button.textContent ?? '');
          }
        }
        return names;
      });
      expect(covered).toEqual([]);

      if (viewport.width <= NARROW_LIMIT) {
        await expect(page.getByRole('button', { name: 'Valikko' })).toBeVisible();
        // The picture comes after the heading on a narrow screen.
        const titleBottom = await page.locator('.public-hero__title').evaluate((element) => element.getBoundingClientRect().bottom);
        const imageTop = await page.locator('.hero-device__image').evaluate((element) => element.getBoundingClientRect().top);
        expect(imageTop).toBeGreaterThan(titleBottom);
      } else {
        await expect(page.getByRole('navigation', { name: 'Sivuston valikko' })).toBeVisible();
      }

      // Body text is at least 18 px on every size.
      const smallest = await page.evaluate(() => {
        let minimum = 1000;
        for (const element of Array.from(document.querySelectorAll('.public-hero__lead, .feature-card__text, .public-promise__text, .public-nav__link'))) {
          minimum = Math.min(minimum, Number.parseFloat(getComputedStyle(element).fontSize));
        }
        return minimum;
      });
      expect(smallest).toBeGreaterThanOrEqual(18);

      const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui-public-01');
      await page.screenshot({
        path: path.join(directory, `public-home-${viewport.width}x${viewport.height}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }

  test('shows the features in one column on a phone and two on a tablet', async ({ page }) => {
    const columns: Record<number, number> = { 390: 1, 768: 2, 1440: 3 };
    for (const width of [390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto('/');
      const count = await page.locator('.public-features__grid').evaluate(
        (element) => getComputedStyle(element).gridTemplateColumns.split(' ').length,
      );
      expect(count).toBe(columns[width]);
    }
  });
});
