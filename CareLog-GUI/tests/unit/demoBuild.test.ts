import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

// The demo build keeps the synthetic preview views, but no backend, tracking or storage code.
// '.demo-notice{' is the minified notice style, which only this build loads.
const requiredMarkers = [
  'Tutustu esittelyversioon',
  'Esittelyversio – vain esimerkkitietoja',
  'Hilma Virtanen',
  '.demo-notice{',
];
const forbiddenMarkers = [
  'localStorage',
  'sessionStorage',
  'indexedDB',
  'geolocation',
  'sendBeacon',
  'googleapis',
  'google-analytics',
  'googletagmanager',
  'XMLHttpRequest',
  'WebSocket',
  '/api/',
];
const textExtensions = ['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt'];
// The demo has its own budget: it ships the same images as the production build (budget
// 2 400 000 bytes in productionBuild.test.ts) plus about 275 kB of preview views and synthetic
// data that the production build drops. The extra 350 000 bytes cover that code only.
const maximumBundleBytes = 2750 * 1000;

let outputDirectory = '';

function listFiles(directory: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const entryPath = path.join(directory, entry.name);
    if (entry.isDirectory()) {
      files.push(...listFiles(entryPath));
    } else {
      files.push(entryPath);
    }
  }
  return files;
}

function readTextFiles(directory: string): string {
  let content = '';
  for (const file of listFiles(directory)) {
    if (textExtensions.includes(path.extname(file))) {
      content += readFileSync(file, 'utf8');
    }
  }
  return content;
}

beforeAll(() => {
  outputDirectory = mkdtempSync(path.join(tmpdir(), 'sujuvast-demo-build-'));
  const vite = path.resolve('node_modules/vite/bin/vite.js');
  execFileSync(
    process.execPath,
    [vite, 'build', '--mode', 'demo', '--outDir', outputDirectory, '--emptyOutDir'],
    {
      env: { ...process.env, NODE_ENV: 'production' },
      stdio: 'pipe',
    },
  );
}, 120000);

afterAll(() => {
  rmSync(outputDirectory, { recursive: true, force: true });
});

describe('demo build', () => {
  it('contains the demo entry, the notice and the synthetic data', () => {
    const content = readTextFiles(outputDirectory);
    for (const marker of requiredMarkers) {
      expect(content).toContain(marker);
    }
  });

  it('contains no storage, location, tracking or backend calls', () => {
    const content = readTextFiles(outputDirectory);
    for (const marker of forbiddenMarkers) {
      expect(content).not.toContain(marker);
    }
  });

  it('ships no source maps or environment files', () => {
    for (const file of listFiles(outputDirectory)) {
      expect(file.endsWith('.map')).toBe(false);
      expect(path.basename(file).startsWith('.env')).toBe(false);
    }
  });

  it('loads every entry resource from its own assets', () => {
    const page = readFileSync(path.join(outputDirectory, 'index.html'), 'utf8');
    const document = new DOMParser().parseFromString(page, 'text/html');
    for (const element of document.querySelectorAll('[src], link[href]')) {
      const address = element.getAttribute('src') || element.getAttribute('href') || '';
      expect(address.startsWith('/assets/')).toBe(true);
    }
  });

  it('stays within the bundle size budget', () => {
    let totalBytes = 0;
    for (const file of listFiles(outputDirectory)) {
      totalBytes += statSync(file).size;
    }
    expect(totalBytes).toBeLessThanOrEqual(maximumBundleBytes);
  });
});
