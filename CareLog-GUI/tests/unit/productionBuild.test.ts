import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const demoMarkers = [
  'Hilma Virtanen',
  'Esimerkkiasiakas',
  'Kauppa-asiointi',
  'Tämän viikon yhteenveto',
  'Kehitysesikatselu',
  'dev-preview-button',
];

const maximumImageBytes = 600 * 1024;

let outputDirectory = '';

beforeAll(() => {
  outputDirectory = mkdtempSync(path.join(tmpdir(), 'sujuvast-build-'));
  const vite = path.resolve('node_modules/vite/bin/vite.js');
  execFileSync(process.execPath, [vite, 'build', '--outDir', outputDirectory, '--emptyOutDir'], {
    env: { ...process.env, NODE_ENV: 'production' },
    stdio: 'pipe',
  });
}, 120000);

afterAll(() => {
  rmSync(outputDirectory, { recursive: true, force: true });
});

describe('production build', () => {
  it('contains no demo data or development preview controls', () => {
    const assets = path.join(outputDirectory, 'assets');
    let checkedScripts = 0;
    for (const name of readdirSync(assets)) {
      if (!name.endsWith('.js')) {
        continue;
      }
      const content = readFileSync(path.join(assets, name), 'utf8');
      checkedScripts += 1;
      for (const marker of demoMarkers) {
        expect(content).not.toContain(marker);
      }
    }
    expect(checkedScripts).toBeGreaterThan(0);
  });

  it('keeps the decorative images within the size budget', () => {
    const assets = path.join(outputDirectory, 'assets');
    let totalBytes = 0;
    for (const name of readdirSync(assets)) {
      if (name.endsWith('.webp')) {
        totalBytes += statSync(path.join(assets, name)).size;
      }
    }
    expect(totalBytes).toBeGreaterThan(0);
    expect(totalBytes).toBeLessThanOrEqual(maximumImageBytes);
  });
});
