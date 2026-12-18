import path from 'node:path';
import { expect, test } from '@playwright/test';

// GUI-PUBLIC-02A: the introduction page on every screen size of the public pages.
const viewports = [
  { width: 1920, height: 1080 },
  { width: 1440, height: 900 },
  { width: 1280, height: 800 },
  { width: 768, height: 1024 },
  { width: 390, height: 844 },
  { width: 320, height: 568 },
];

test.describe('GUI-PUBLIC-02A introduction page', () => {
  test('makes no request to the API and sets no cookie', async ({ page }) => {
    const apiRequests: string[] = [];
    page.on('request', (request) => {
      if (new URL(request.url()).pathname.startsWith('/api/')) {
        apiRequests.push(request.url());
      }
    });
    await page.goto('/esittely');
    await page.waitForLoadState('networkidle');
    expect(apiRequests).toEqual([]);
    expect(await page.context().cookies()).toEqual([]);
  });

  test('opens the security section from its link', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/esittely#tietoturva');
    const section = page.locator('#tietoturva');
    await expect(section.getByRole('heading', { name: 'Tietoturva' })).toBeInViewport();
  });

  for (const viewport of viewports) {
    test(`fits ${viewport.width}×${viewport.height}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await page.goto('/esittely');
      await page.evaluate(async () => {
        await document.fonts.ready;
      });

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBe(0);
      await expect(page.getByRole('heading', { level: 1, name: 'Näin Sujuvast helpottaa arkea' })).toBeInViewport();
      await expect(page.getByRole('main').getByRole('link', { name: 'Kirjaudu sisään' })).toBeVisible();

      const smallest = await page.evaluate(() => {
        let minimum = 1000;
        for (const element of Array.from(document.querySelectorAll('.public-hero__lead, .intro-step__text, .intro-feature__points li, .intro-ease li'))) {
          minimum = Math.min(minimum, Number.parseFloat(getComputedStyle(element).fontSize));
        }
        return minimum;
      });
      expect(smallest).toBeGreaterThanOrEqual(18);

      const directory = path.resolve(test.info().project.testDir, '..', '..', 'test-results', 'screenshots', 'gui-public-02a');
      await page.screenshot({
        path: path.join(directory, `public-intro-${viewport.width}x${viewport.height}.png`),
        fullPage: true,
        animations: 'disabled',
      });
    });
  }
});
