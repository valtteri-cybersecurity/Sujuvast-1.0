import { createHmac } from 'node:crypto';
import { expect, test } from '@playwright/test';
import type { Page, Request } from '@playwright/test';

// The account of the run comes from the environment and is never written to a file. The owner
// creates it in the running backend process (the local runtime makes new keys at every start).
const email = process.env.CARELOG_E2E_EMAIL ?? '';
const password = process.env.CARELOG_E2E_PASSWORD ?? '';
const totpSecret = process.env.CARELOG_E2E_TOTP_SECRET ?? '';

const BASE32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

function base32Bytes(text: string): Buffer {
  let bits = '';
  for (const character of text.replace(/=+$/, '').toUpperCase()) {
    const index = BASE32.indexOf(character);
    if (index < 0) {
      throw new Error('Invalid TOTP secret');
    }
    bits += index.toString(2).padStart(5, '0');
  }
  const bytes: number[] = [];
  for (let offset = 0; offset + 8 <= bits.length; offset += 8) {
    bytes.push(Number.parseInt(bits.slice(offset, offset + 8), 2));
  }
  return Buffer.from(bytes);
}

/** RFC 6238 with HMAC-SHA256, 30 second steps and 6 digits, as carelog/security/totp.py. */
function totpCode(secret: string, now: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(now / 30000)));
  const digest = createHmac('sha256', base32Bytes(secret)).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const value = (digest.readUInt32BE(offset) & 0x7fffffff) % 1000000;
  return String(value).padStart(6, '0');
}

/** A code of a fresh time step, so that a code used before is never sent again. */
async function freshCode(): Promise<string> {
  const remaining = 30000 - (Date.now() % 30000);
  if (remaining < 5000) {
    await new Promise((resolve) => setTimeout(resolve, remaining + 500));
  }
  return totpCode(totpSecret, Date.now());
}

async function signIn(page: Page) {
  await page.goto('/kirjaudu');
  await page.getByLabel('Sähköposti tai käyttäjätunnus').fill(email);
  await page.getByLabel('Salasana', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Kirjaudu sisään' }).click();
  await page.getByLabel('Vahvistuskoodi').fill(await freshCode());
  await page.getByRole('button', { name: 'Vahvista' }).click();
}

test.describe.serial('APP-INT-01B frontend and backend', () => {
  test.skip(!email || !password || !totpSecret, 'CARELOG_E2E_EMAIL, _PASSWORD and _TOTP_SECRET are not set');

  let page: Page;
  const businessRequests: Request[] = [];
  let listedOrganizations: number[] = [];

  test.beforeAll(async ({ browser }) => {
    page = await browser.newPage();
    page.on('request', (request) => {
      const path = new URL(request.url()).pathname;
      if (path.startsWith('/api/v1/') && !path.startsWith('/api/v1/auth/')) {
        businessRequests.push(request);
      }
    });
    page.on('response', async (response) => {
      if (new URL(response.url()).pathname === '/api/v1/auth/organizations' && response.ok()) {
        const rows = (await response.json()) as { id: number }[];
        listedOrganizations = rows.map((row) => row.id);
      }
    });
  });

  test.afterAll(async () => {
    await page.close();
  });

  test('a page after sign-in needs a session', async () => {
    await page.goto('/etusivu');
    await expect(page).toHaveURL(/\/kirjaudu$/);
    expect(businessRequests).toHaveLength(0);
  });

  test('a wrong password gets the one generic answer', async () => {
    await page.goto('/kirjaudu');
    await page.getByLabel('Sähköposti tai käyttäjätunnus').fill(email);
    await page.getByLabel('Salasana', { exact: true }).fill(`${password}-wrong`);
    await page.getByRole('button', { name: 'Kirjaudu sisään' }).click();
    await expect(page.getByText('Kirjautuminen epäonnistui. Tarkista tiedot ja yritä uudelleen.')).toBeVisible();
    await expect(page.getByLabel('Vahvistuskoodi')).toHaveCount(0);
  });

  test('password and one-time code open a session kept only in HttpOnly cookies', async () => {
    await signIn(page);
    const chooser = page.getByRole('list', { name: 'Valitse organisaatio' });
    if (await chooser.isVisible().catch(() => false)) {
      await chooser.getByRole('button').first().click();
    }
    await expect(page).toHaveURL(/\/etusivu$/);

    const cookies = await page.context().cookies();
    const session = cookies.find((cookie) => cookie.name === '__Host-carelog_session');
    expect(session?.httpOnly).toBe(true);
    expect(session?.sameSite).toBe('Strict');
    expect(cookies.find((cookie) => cookie.name === '__Host-carelog_mfa')).toBeUndefined();
    const stored = await page.evaluate(() => window.localStorage.length + window.sessionStorage.length);
    expect(stored).toBe(0);
  });

  test('business requests carry only an organization the server listed', async () => {
    await page.goto('/palvelut');
    await expect(page.getByRole('heading', { name: 'Palvelut' })).toBeVisible();
    await page.goto('/kaynnit');
    await page.waitForLoadState('networkidle');

    expect(listedOrganizations.length).toBeGreaterThan(0);
    expect(businessRequests.length).toBeGreaterThan(0);
    for (const request of businessRequests) {
      const organization = Number(request.headers()['x-organization-id']);
      expect(listedOrganizations).toContain(organization);
    }
    const paths = businessRequests.map((request) => new URL(request.url()).pathname);
    expect(paths).toContain('/api/v1/services');
    expect(paths).toContain('/api/v1/visits');
  });

  test('a service saved in the view is stored by the backend', async () => {
    const name = `APP-INT palvelu ${Date.now()}`;
    await page.goto('/palvelut');
    await page.getByRole('button', { name: 'Uusi palvelu' }).first().click();
    await page.getByLabel('Palvelun nimi').fill(name);
    const saved = page.waitForResponse(
      (response) => new URL(response.url()).pathname === '/api/v1/services' && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Tallenna', exact: true }).click();
    const response = await saved;
    expect(response.status()).toBe(201);
    expect(response.request().headers()['x-csrf-token']).toBeTruthy();

    await page.reload();
    await expect(page.getByText(name).first()).toBeVisible();
  });

  test('1.0 clients answer by the alias gate (X3)', async () => {
    // The alias storage is fail-closed until the owner opens alias activation. This records the
    // state; it opens no gate.
    const answer = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/v1/alias-clients');
    await page.goto('/asiakkaat');
    const status = (await answer).status();
    test.info().annotations.push({ type: 'X3', description: `GET /v1/alias-clients answered ${status}` });
    expect([200, 403, 503]).toContain(status);
  });

  test('sign-out ends the session on the server', async () => {
    await page.goto('/etusivu');
    await page.getByRole('button', { name: 'Kirjaudu ulos' }).first().click();
    await expect(page).toHaveURL(/\/kirjaudu$/);

    const answer = await page.request.get('/api/v1/auth/session');
    expect(answer.status()).toBe(401);
    await page.goto('/etusivu');
    await expect(page).toHaveURL(/\/kirjaudu$/);
  });
});
