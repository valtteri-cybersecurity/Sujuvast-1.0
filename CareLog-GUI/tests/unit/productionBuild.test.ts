import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

// APP-INT-01B: the production build now holds the pages after sign-in with the HTTP gateways.
// Their labels, placeholders and the texts a page shows only for a preview gateway are part of
// the components, so only demo data and preview-only controls stay in this list; every string of
// the mock modules is also checked below.
const demoMarkers = [
  'Kehitysesikatselu: Siirry etusivulle',
  'Hilma Virtanen',
  'Esimerkkiasiakas',
  'Kauppa-asiointi',
  'Tavaroiden kotiinkanto',
  'Tiistai 21. tammikuuta',
  '6 h 45 min',
  'dev-preview-button',
  'Asennustyö',
  'Konsultointi',
  'Aamukierros',
  'Esimerkkiapteekki',
  // GUI-04: the visits calendar, the search and their preview data.
  'Pankkiasiointi',
  // GUI-05/06: the client and service views and their preview data.
  'Ylläpitotyö',
  'Laitteiden ja tarvikkeiden asennus',
  'asiakas2@example.com',
  '040 000 0001',
  'Arkistoi asiakas',
  'Tallennetut reitit',
  // The client views of both profiles and the alias preview data.
  'Sukunimi',
  'Pikku Pihlaja',
  // GUI-07B: the route register and its preview routes and places.
  'Hilman pankkiasiointi',
  'Tarvikkeiden hankinta',
  'Koti–Pankki',
  'Esimerkkipankki',
  // GUI-08: the report view and its synthetic preview figures.
];

// The pages after sign-in and their sign-in steps are in the production build.
const productionPageMarkers = [
  // GUI-PUBLIC-01: the public home page is part of the production build.
  'Mitä Sujuvast tarjoaa?',
  // GUI-PUBLIC-02A: the introduction page.
  'Näin Sujuvast helpottaa arkea',
  // GUI-PUBLIC-03A: the privacy page without the statement draft.
  'Yksityisyytesi on tärkeä.',
  'Tietosuojaseloste julkaistaan ennen palvelun käyttöönottoa.',
  'Vahva tietoturva on ollut Sujuvastin suunnittelun lähtökohtana alusta asti.',
  'Vahvistuskoodi',
  'Valitse organisaatio',
  'Tallenna käynti',
  'Kutsumanimi',
  'Hae palvelua',
  'Tallenna reitti',
  'Vie Exceliin',
];


// GUI-PUBLIC-03A: the draft of the privacy statement stays in development until the
// GUI-PUBLIC-03B gate.
const privacyDraftMarkers = [
  'Täydennetään ennen julkaisua.',
  'Luonnos. Seloste täydennetään',
  'Sisällysluettelo',
  'Kutsumanimimalli',
  'Valvontaviranomainen',
  'välttämättömiä evästeitä',
];

const textExtensions = ['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt'];
const maximumImageBytes = 600 * 1024;
// APP-INT-01B: raised from 2400 kB, as the build now ships the pages after sign-in and their images.
const maximumBundleBytes = 2800 * 1000;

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
  it('uses demo markers that still exist in the source code', () => {
    const sources = listFiles(path.resolve('src'));
    let sourceText = '';
    for (const file of sources) {
      if (file.endsWith('.ts') || file.endsWith('.tsx')) {
        sourceText += readFileSync(file, 'utf8');
      }
    }
    for (const marker of demoMarkers) {
      expect(sourceText).toContain(marker);
    }
  });

  it('contains no demo data or development preview controls', () => {
    const content = readTextFiles(outputDirectory);
    expect(content).toContain('Kirjaudu sisään');
    for (const marker of demoMarkers) {
      expect(content).not.toContain(marker);
    }
  });

  it('leaves the privacy statement draft out', () => {
    const content = readTextFiles(outputDirectory);
    for (const marker of privacyDraftMarkers) {
      expect(content).not.toContain(marker);
    }
  });

  it('contains the pages after sign-in', () => {
    const content = readTextFiles(outputDirectory);
    for (const marker of productionPageMarkers) {
      expect(content).toContain(marker);
    }
  });

  it('contains no string of the mock modules that only the mocks use', () => {
    const mockDirectory = path.resolve('src/mocks');
    let otherSource = '';
    for (const file of listFiles(path.resolve('src'))) {
      if (!file.startsWith(mockDirectory) && (file.endsWith('.ts') || file.endsWith('.tsx'))) {
        otherSource += readFileSync(file, 'utf8');
      }
    }
    const mockOnly: string[] = [];
    for (const file of listFiles(mockDirectory)) {
      const source = readFileSync(file, 'utf8');
      for (const match of source.matchAll(/'([^'\\\n]{6,})'/g)) {
        if (!otherSource.includes(match[1])) {
          mockOnly.push(match[1]);
        }
      }
    }
    expect(mockOnly.length).toBeGreaterThan(100);
    const content = readTextFiles(outputDirectory);
    for (const literal of mockOnly) {
      expect(content).not.toContain(literal);
    }
  });

  it('ships no source maps or environment files', () => {
    for (const file of listFiles(outputDirectory)) {
      expect(file.endsWith('.map')).toBe(false);
      expect(path.basename(file).startsWith('.env')).toBe(false);
    }
  });

  it('keeps the entry page compatible with a strict content security policy', () => {
    const page = readFileSync(path.join(outputDirectory, 'index.html'), 'utf8');
    const document = new DOMParser().parseFromString(page, 'text/html');

    for (const script of document.querySelectorAll('script')) {
      expect(script.getAttribute('src')?.startsWith('/assets/')).toBe(true);
      expect(script.textContent).toBe('');
    }
    expect(document.querySelectorAll('style, [style]')).toHaveLength(0);
    for (const element of document.querySelectorAll('[src], link[href]')) {
      const address = element.getAttribute('src') || element.getAttribute('href') || '';
      expect(address.startsWith('/assets/')).toBe(true);
    }
  });

  it('loads no stylesheet resources from other origins', () => {
    for (const file of listFiles(outputDirectory)) {
      if (!file.endsWith('.css')) {
        continue;
      }
      const styles = readFileSync(file, 'utf8');
      expect(styles).not.toContain('http://');
      expect(styles).not.toContain('https://');
      expect(styles).not.toContain('url(//');
    }
  });

  it('stays within the image and bundle size budgets', () => {
    let imageBytes = 0;
    let totalBytes = 0;
    for (const file of listFiles(outputDirectory)) {
      const size = statSync(file).size;
      totalBytes += size;
      if (file.endsWith('.webp')) {
        imageBytes += size;
      }
    }
    expect(imageBytes).toBeGreaterThan(0);
    expect(imageBytes).toBeLessThanOrEqual(maximumImageBytes);
    expect(totalBytes).toBeLessThanOrEqual(maximumBundleBytes);
  });
});
