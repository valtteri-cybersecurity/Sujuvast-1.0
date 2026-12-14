import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';

// RECEIPT-04/05: Kuittivarasto and the receipts of the visit completion, on the development
// preview (synthetic receipts in memory; nothing is sent to a server).
test.use({
  locale: 'fi-FI',
  timezoneId: 'Europe/Helsinki',
  launchOptions: { args: ['--lang=fi-FI'], env: { ...process.env, LANGUAGE: 'fi_FI' } },
});

const NOW = new Date('2026-12-08T10:30:00Z');
const viewports = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
];

function watchProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on('pageerror', (error) => problems.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') {
      problems.push(`console error: ${message.text()}`);
    }
  });
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.hostname !== '127.0.0.1' && url.hostname !== 'localhost') {
      problems.push(`external request: ${url.origin}`);
    }
  });
  return problems;
}

async function openReceipts(page: Page) {
  await page.clock.setFixedTime(NOW);
  await page.goto('/kuitit');
  await expect(page.getByRole('heading', { level: 1, name: 'Kuittivarasto' })).toBeAttached();
}

for (const viewport of viewports) {
  const label = `${viewport.width}x${viewport.height}`;

  test(`Kuittivarasto lists, filters and adds receipts (${label})`, async ({ page }) => {
    const problems = watchProblems(page);
    await page.setViewportSize(viewport);
    await openReceipts(page);

    const summary = page.locator('.receipts__summary');
    await expect(summary).toContainText(/2 kuittia · 24,40/);
    const rows = page.getByRole('list', { name: 'Kuitit' }).getByRole('listitem');
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText('2.12.2026');
    await expect(rows.first().getByLabel('Kuva liitetty')).toBeVisible();

    // One large main action
    const add = page.getByRole('button', { name: 'Lisää kuitti' });
    const box = await add.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(48);

    // Client filter: the receipts of one client, then those without a client
    await page.getByLabel('Asiakas').selectOption({ label: 'Aino' });
    await expect(summary).toContainText(/1 kuitti · 18,40/);
    await page.getByLabel('Asiakas').selectOption({ label: 'Ilman asiakasta' });
    await expect(summary).toContainText(/1 kuitti · 6,00/);
    await page.getByLabel('Asiakas').selectOption({ label: 'Kaikki asiakkaat' });

    // A new company cost
    await add.click();
    await expect(page.getByLabel('Ostopaikka')).toHaveCount(0);
    await page.getByLabel('Summa (€)').fill('3,50');
    await page.getByRole('button', { name: 'Tallenna kuitti' }).click();
    await expect(page.getByText(/Kuitti tallennettu/)).toBeVisible();
    await expect(summary).toContainText(/3 kuittia · 27,90/);

    // A customer purchase needs a client
    await page.getByRole('button', { name: 'Lisää kuitti' }).click();
    await page.getByLabel('Summa (€)').fill('5');
    await page.getByRole('button', { name: 'Asiakkaan ostos' }).click();
    await page.getByRole('button', { name: 'Tallenna kuitti' }).click();
    await expect(page.getByText('Valitse asiakas.')).toBeVisible();
    await page.getByLabel('Asiakas').selectOption({ label: 'Veikko' });
    await page.getByRole('button', { name: 'Tallenna kuitti' }).click();
    await expect(summary).toContainText(/4 kuittia · 32,90/);
    await page.getByLabel('Asiakas').selectOption({ label: 'Veikko' });
    await expect(summary).toContainText(/1 kuitti · 5,00/);

    expect(problems).toEqual([]);
  });

  test(`the visit completion saves its receipts after the visit (${label})`, async ({ page }) => {
    const problems = watchProblems(page);
    await page.setViewportSize(viewport);
    await page.clock.setFixedTime(NOW);
    await page.goto('/luo-kaynti');
    await page.locator('.visit-modes').getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
    const form = page.getByRole('form', { name: 'Merkitse toteutuneeksi' });
    await expect(page.locator('#complete-visit-toggle, .visit-pick').first()).toBeVisible();
    if (viewport.width < 1024) {
      await page.locator('#complete-visit-toggle').click();
    }
    await page.locator('.visit-pick', { hasText: 'Asiakaskäynti' }).click();

    await form.getByRole('button', { name: 'Lisävalinnat' }).click();
    for (const amount of ['4,20', '12,50']) {
      await form.getByRole('button', { name: 'Lisää kuitti' }).click();
      await form.getByLabel('Summa (€)').fill(amount);
      await form.getByRole('button', { name: 'Lisää kuitti käynnille' }).click();
    }
    await expect(form.getByRole('list', { name: 'Käynnin kuitit' }).getByRole('listitem')).toHaveCount(2);

    await form.getByRole('button', { name: 'Merkitse toteutuneeksi' }).click();
    await expect(page.getByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeVisible();
    await expect(page.getByText('2 kuittia tallennettu.')).toBeVisible();
    expect(problems).toEqual([]);
  });
}
