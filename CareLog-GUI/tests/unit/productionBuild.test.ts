import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const demoMarkers = [
  'Hilma Virtanen',
  'Esimerkkiasiakas',
  'Kauppa-asiointi',
  'Tavaroiden kotiinkanto',
  'Tiistai 21. tammikuuta',
  'Tämän viikon yhteenveto',
  'Suunnitellut käynnit',
  '6 h 45 min',
  'Kehitysesikatselu',
  'dev-preview-button',
  'Pikamerkintä',
  'Alanavigaatio',
  'luo-kaynti',
  'Asennustyö',
  'Tallenna käynti',
  'Konsultointi',
  'Laajanäkymä',
  'Hilman lähikauppa',
  'Aamukierros',
  'Esimerkkiapteekki',
  'Lisää uusi kohde',
  'Oma nimi kohteelle',
  'Lisää välikohde',
  'Paluu lähtöpaikkaan',
  'Esimerkkietäisyydet',
  'Manuaalinen reitti',
  'Kirjaa matka',
  'Matka kirjattiin',
  'Täytä manuaalisesti',
  'Asiointikohde',
  'Esikatselu: esimerkkitulokset',
  'Google Maps ei ole vielä käytössä',
  'Tallenna vakioreitiksi',
  // GUI-04: the visits calendar, the search and their preview data.
  'Pankkiasiointi',
  'Viikolle suunnitellut',
  'Hakutulokset',
  'Lisäkuluja ei vielä tallenneta',
  'Merkitse toteutuneeksi',
  'Valitse käynti',
  'Kuvaa kuitti',
  'Kuittia ei vielä tallenneta',
  'Lisää matkaosuus',
  // GUI-05/06: the client and service views and their preview data.
  'Ylläpitotyö',
  'Laitteiden ja tarvikkeiden asennus',
  'asiakas2@example.com',
  '040 000 0001',
  'Uusi asiakas',
  'Hae asiakasta',
  'Arkistoi asiakas',
  'Uusi palvelu',
  'Hae palvelua',
  'Arkistoi palvelu',
  'Tallennetut reitit',
  'Palauta aktiiviseksi',
  // GUI-07B: the route register and its preview routes and places.
  'Reittien välilehdet',
  'Uusi asiakasreitti',
  'Uusi oma reitti',
  'Uusi asiointikohde',
  'Hilman pankkiasiointi',
  'Tarvikkeiden hankinta',
  'Koti–Pankki',
  'Esimerkkipankki',
  'Esimerkkihakutulos',
  'Sisällytä paluumatka',
  'Tallenna reitti',
  // GUI-08: the report view and its synthetic preview figures.
  'Laskennallinen palvelutulo',
  'Palvelutulo − kulut',
  'Raportin jakso',
  'Vie Exceliin',
  'Esikatselu: luvut ovat synteettistä esimerkkidataa',
  'Kuukausittain',
  // SST-DEMO: the entry button and the notice of the static demo build.
  'Tutustu esittelyversioon',
  'Esittelyversio – vain esimerkkitietoja',
  'demo-entry-button',
  'demo-notice',
];

const textExtensions = ['.html', '.js', '.mjs', '.css', '.json', '.svg', '.txt'];
const maximumImageBytes = 600 * 1024;
const maximumBundleBytes = 2400 * 1000;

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
