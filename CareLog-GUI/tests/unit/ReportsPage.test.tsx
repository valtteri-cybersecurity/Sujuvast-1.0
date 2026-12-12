import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';
import type { ReportFigures, ReportGateway, ReportQuery } from '../../src/features/reports/reportGateway';
import { FILE_KEPT_MS } from '../../src/features/reports/ReportExport';
import { ReportsPage } from '../../src/features/reports/ReportsPage';

const NOW = new Date('2026-12-08T10:30:00Z');

function figures(changes: Partial<ReportFigures> = {}): ReportFigures {
  return {
    completedVisitCount: 0,
    plannedVisitCount: 0,
    cancelledVisitCount: 0,
    partialWeekPlannedVisitCount: 0,
    completedMinutes: 0,
    completedVisitsWithoutDuration: 0,
    plannedMinutes: 0,
    plannedVisitsWithoutDuration: 0,
    distanceHundredths: 0,
    completedVisitsWithoutDistance: 0,
    distanceSources: null,
    serviceValueCents: 0,
    completedVisitsWithoutValue: 0,
    expenses: { kind: 'known', totalCents: 0 },
    ...changes,
  };
}

const OPTIONS = {
  clients: [
    { id: 6, name: 'Hilma Esimerkki', archived: false },
    { id: 7, name: 'Aino Esimerkki', archived: false },
  ],
  services: [{ id: 2, name: 'Kauppa-asiointi', archived: false }],
};

interface StubGateway extends ReportGateway {
  loadFigures: ReturnType<typeof vi.fn<(query: ReportQuery) => Promise<ReportFigures>>>;
}

function stubGateway(
  figuresFor: (query: ReportQuery) => ReportFigures | Promise<ReportFigures>,
  changes: Partial<ReportGateway> = {},
): StubGateway {
  return {
    isPreview: false,
    combinedFilter: false,
    loadOptions: vi.fn(async () => OPTIONS),
    loadFigures: vi.fn(async (query: ReportQuery) => figuresFor(query)),
    exportReport: null,
    ...changes,
  } as StubGateway;
}

function renderPage(gateway: ReportGateway, address = '/raportit') {
  return render(
    <MemoryRouter initialEntries={[address]}>
      <Routes>
        <Route path="/raportit" element={<ReportsPage gateway={gateway} />} />
      </Routes>
    </MemoryRouter>,
  );
}

/** The figure tile with the given label. */
function tile(label: string): HTMLElement {
  const term = screen.getByText(label, { selector: '.calendar-summary__label' });
  return term.closest('.reports-tile') as HTMLElement;
}

/** The text with the non-breaking spaces of the Finnish number format as plain spaces. */
function plain(element: HTMLElement): string {
  return (element.textContent ?? '').replace(/\s/gu, ' ');
}

function asked(gateway: StubGateway): ReportQuery[] {
  const queries: ReportQuery[] = [];
  for (const call of gateway.loadFigures.mock.calls) {
    queries.push(call[0]);
  }
  return queries;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('Raportit', () => {
  it('shows the month in Finnish money, kilometres and hours beside the previous month, from the gateway only', async () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    const gateway = stubGateway((query) => {
      if (query.from === '2026-12-01') {
        return figures({
          completedVisitCount: 12,
          plannedVisitCount: 3,
          cancelledVisitCount: 1,
          completedMinutes: 510,
          plannedMinutes: 90,
          distanceHundredths: 234560,
          serviceValueCents: 123450,
          expenses: { kind: 'known', totalCents: 2000 },
        });
      }
      return figures({
        completedVisitCount: 10,
        completedMinutes: 450,
        distanceHundredths: 200000,
        serviceValueCents: 100000,
        expenses: { kind: 'known', totalCents: 1000 },
      });
    });
    renderPage(gateway);

    expect(screen.getByRole('heading', { level: 1, name: 'Raportit' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Joulukuu 2026/ })).toBeInTheDocument();
    expect(asked(gateway)).toEqual([
      { from: '2026-12-01', to: '2026-12-31', clientId: null, serviceId: null },
      { from: '2026-11-01', to: '2026-11-30', clientId: null, serviceId: null },
    ]);

    expect(plain(tile('Toteutuneet käynnit'))).toContain('12suunniteltu 3 · peruttu 1Edellinen kuukausi: 10 (+2)');
    expect(plain(tile('Toteutunut työaika'))).toContain('8 h 30 minsuunniteltujen arvio 1 h 30 minEdellinen kuukausi: 7 h 30 min (+1 h)');
    expect(plain(tile('Kilometrit'))).toContain('2 345,6 kmEdellinen kuukausi: 2 000 km (+345,6 km)');
    expect(plain(tile('Laskennallinen palvelutulo'))).toContain('1 234,50 €laskettu hinnoista, ei maksettu tulo');
    expect(plain(tile('Kulut'))).toContain('20,00 €Edellinen kuukausi: 10,00 € (+10,00 €)');
    expect(plain(tile('Palvelutulo − kulut'))).toContain('1 214,50 €ei kirjanpidon tulosEdellinen kuukausi: 990,00 € (+224,50 €)');
    expect(screen.queryByText(/Esikatselu/)).not.toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Puuttuvat tiedot' })).not.toBeInTheDocument();

    const compare = screen.getByRole('group', { name: 'Kilometrit' });
    expect(plain(compare)).toContain('Joulukuu 20262 345,6 km');
    expect(plain(compare)).toContain('Marraskuu 20262 000 km');
    expect(setItem).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it('names the expenses of a client and the difference missing, never zero, and gives them no comparison', async () => {
    const gateway = stubGateway(() =>
      figures({ completedVisitCount: 2, serviceValueCents: 6800, expenses: { kind: 'not-by-filter' } }),
    );
    renderPage(gateway, '/raportit?asiakas=6');
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(screen.getByRole('combobox', { name: 'Asiakas' })).toHaveValue('Hilma Esimerkki');
    expect(asked(gateway)[0]).toEqual({ from: '2026-12-01', to: '2026-12-31', clientId: 6, serviceId: null });
    const expenses = tile('Kulut');
    expect(plain(expenses)).toContain('Ei eritelty');
    expect(plain(expenses)).toContain('kuluja ei kohdisteta asiakkaalle tai palvelulle');
    expect(plain(expenses)).not.toContain('0,00');
    expect(plain(expenses)).not.toContain('Edellinen');
    const difference = tile('Palvelutulo − kulut');
    expect(plain(difference)).toContain('Ei laskettavissa');
    expect(plain(difference)).not.toContain('Edellinen');

    await userEvent.setup().click(screen.getByRole('button', { name: 'Poista rajaukset' }));
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Asiakas' })).toHaveValue(''));
    // The button went away with the filters; the focus is on the first filter, not lost.
    expect(screen.queryByRole('button', { name: 'Poista rajaukset' })).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Asiakas' })).toHaveFocus();
  });

  it('does not call a period empty while its cancelled visits are not known', async () => {
    const gateway = stubGateway(() => figures({ cancelledVisitCount: null, expenses: { kind: 'not-by-filter' } }));
    renderPage(gateway, '/raportit?palvelu=2');
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(screen.queryByText('Valitulla jaksolla ei ole käyntejä.')).not.toBeInTheDocument();
    expect(plain(tile('Toteutuneet käynnit'))).toContain('0suunniteltu 0');
    expect(plain(tile('Toteutuneet käynnit'))).not.toContain('peruttu');
  });

  it('marks a partial figure and compares no figure that misses visits in either period', async () => {
    const gateway = stubGateway((query) => {
      if (query.from === '2026-12-01') {
        return figures({
          completedVisitCount: 3,
          completedMinutes: 120,
          distanceHundredths: 1000,
          completedVisitsWithoutDistance: 1,
          serviceValueCents: 5000,
        });
      }
      return figures({
        completedVisitCount: 4,
        completedMinutes: 60,
        completedVisitsWithoutDuration: 3,
        distanceHundredths: 800,
        serviceValueCents: 4000,
      });
    });
    renderPage(gateway);
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    const time = plain(tile('Toteutunut työaika'));
    expect(time).not.toContain('osittainen');
    expect(time).not.toContain('Edellinen kuukausi');
    const distance = plain(tile('Kilometrit'));
    expect(distance).toContain('10 kmosittainen luku');
    expect(distance).not.toContain('Edellinen kuukausi');
    expect(plain(tile('Toteutuneet käynnit'))).toContain('Edellinen kuukausi: 4 (−1)');
    expect(plain(tile('Laskennallinen palvelutulo'))).toContain('Edellinen kuukausi: 40,00 € (+10,00 €)');
    expect(plain(screen.getByRole('group', { name: 'Työaika' }))).toContain('Marraskuu 20261 h osittainen');
    const kilometres = plain(screen.getByRole('group', { name: 'Kilometrit' }));
    expect(kilometres).toContain('Joulukuu 202610 km osittainen');
    expect(kilometres).toContain('Marraskuu 20268 km');
    expect(kilometres).not.toContain('8 km osittainen');
    expect(screen.getByRole('group', { name: 'Laskennallinen palvelutulo' })).toBeInTheDocument();
  });

  it('drops a client or service id of the address that names nothing, instead of applying it unseen', async () => {
    const gateway = stubGateway(() => figures());
    renderPage(gateway, '/raportit?asiakas=999&palvelu=2');
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(screen.getByRole('combobox', { name: 'Asiakas' })).toHaveValue('');
    expect(screen.getByRole('combobox', { name: 'Palvelu' })).toHaveValue('Kauppa-asiointi');
    expect(asked(gateway)[0]).toEqual({ from: '2026-12-01', to: '2026-12-31', clientId: null, serviceId: 2 });
    for (const query of asked(gateway)) {
      expect(query.clientId).toBeNull();
    }
  });

  it('tells which data is missing, and says when the period has no visits', async () => {
    const gateway = stubGateway((query) => {
      if (query.from === '2026-12-01') {
        return figures({
          completedVisitCount: 5,
          completedVisitsWithoutDuration: 2,
          completedVisitsWithoutDistance: 1,
          completedVisitsWithoutValue: 1,
          plannedVisitCount: 1,
          plannedVisitsWithoutDuration: 1,
          partialWeekPlannedVisitCount: 1,
          serviceValueCents: 9000,
          expenses: { kind: 'unknown' },
        });
      }
      return figures();
    });
    renderPage(gateway);
    const notes = await screen.findByRole('list', { name: 'Puuttuvat tiedot' });
    expect(within(notes).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Työajasta puuttuu 2 käyntiä, joilta ei ole kestoa.',
      'Kilometreistä puuttuu 1 käynti, jolta ei ole matkaa.',
      'Palvelutulosta puuttuu 1 käynti, jolta puuttuu hinta tai kesto, joten erotusta ei lasketa.',
      'Työaika-arviosta puuttuu 1 käynti, jolta ei ole suunniteltua kestoa.',
      'Lisäksi 1 käynti on suunniteltu viikolle, joka jatkuu jakson ulkopuolelle; sitä ei lasketa mukaan.',
      'Kaikkien käyntien kuluja ei tiedetä, joten kuluja ja erotusta ei näytetä.',
    ]);
    expect(plain(tile('Kulut'))).toContain('Ei tiedossa');
    expect(plain(tile('Palvelutulo − kulut'))).toContain('Ei laskettavissa');
    expect(screen.queryByText('Valitulla jaksolla ei ole käyntejä.')).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edellinen kuukausi' }));
    expect(await screen.findByText('Valitulla jaksolla ei ole käyntejä.')).toBeInTheDocument();
    expect(plain(tile('Toteutuneet käynnit'))).toContain('0suunniteltu 0 · peruttu 0');
  });

  it('moves between weeks, months and years across the turn of the year, also with the keyboard', async () => {
    const gateway = stubGateway(() => figures({ completedVisitCount: 1, distanceHundredths: 450 }));
    const user = userEvent.setup();
    renderPage(gateway);
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });

    await user.click(screen.getByRole('button', { name: 'Viikko' }));
    expect(screen.getByRole('button', { name: 'Viikko' })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByRole('button', { name: /vko 50 \(7\.–13\.12\.2026\)/ })).toBeInTheDocument();
    for (let step = 0; step < 3; step += 1) {
      await user.click(screen.getByRole('button', { name: 'Seuraava viikko' }));
    }
    expect(await screen.findByRole('button', { name: /vko 53 \(28\.12\.2026–3\.1\.2027\)/ })).toBeInTheDocument();
    await waitFor(() =>
      expect(asked(gateway)).toContainEqual({ from: '2026-12-28', to: '2027-01-03', clientId: null, serviceId: null }),
    );
    expect(asked(gateway)).toContainEqual({ from: '2026-12-21', to: '2026-12-27', clientId: null, serviceId: null });
    expect(screen.getByRole('button', { name: 'Tämä viikko' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Kuukausi' }));
    expect(await screen.findByRole('button', { name: /Joulukuu 2026/ })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Seuraava kuukausi' }));
    expect(await screen.findByRole('button', { name: /Tammikuu 2027/ })).toBeInTheDocument();
    await waitFor(() =>
      expect(asked(gateway)).toContainEqual({ from: '2026-12-01', to: '2026-12-31', clientId: null, serviceId: null }),
    );

    screen.getByRole('button', { name: 'Vuosi' }).focus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('button', { name: /Vuosi 2027/ })).toBeInTheDocument();
    const months = await screen.findByRole('list', { name: 'Käynnit kuukausittain 2027' });
    expect(within(months).getAllByRole('listitem')).toHaveLength(12);
    expect(plain(within(months).getAllByRole('listitem')[0])).toBe('Tammikuu1');
    await user.click(screen.getByRole('button', { name: 'Kilometrit', pressed: false }));
    const distances = screen.getByRole('list', { name: 'Kilometrit kuukausittain 2027' });
    expect(plain(within(distances).getAllByRole('listitem')[11])).toBe('Joulukuu4,5 km');
    // A year asks for itself, the year before and each of its months: 14 reports.
    const yearQueries = asked(gateway).filter((query) => query.from >= '2026-01-01' && query.to <= '2027-12-31');
    expect(yearQueries).toContainEqual({ from: '2027-01-01', to: '2027-12-31', clientId: null, serviceId: null });
    expect(yearQueries).toContainEqual({ from: '2026-01-01', to: '2026-12-31', clientId: null, serviceId: null });
    expect(yearQueries).toContainEqual({ from: '2027-02-01', to: '2027-02-28', clientId: null, serviceId: null });
    await user.click(screen.getByRole('button', { name: 'Tämä vuosi' }));
    expect(await screen.findByRole('button', { name: /Vuosi 2026/ })).toBeInTheDocument();
  });

  it('reports a free range and refuses one in the wrong order or longer than 366 days', async () => {
    const gateway = stubGateway(() => figures());
    const user = userEvent.setup();
    renderPage(gateway);
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });

    await user.click(screen.getByRole('button', { name: 'Aikaväli' }));
    const from = screen.getByLabelText('Alkaen');
    const to = screen.getByLabelText('Päättyen');
    expect(from).toHaveValue('2026-12-01');
    expect(to).toHaveValue('2026-12-31');
    expect(await screen.findByText('1.12.2026 – 31.12.2026')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Edellinen/ })).not.toBeInTheDocument();

    const before = gateway.loadFigures.mock.calls.length;
    fireEvent.change(from, { target: { value: '2027-01-05' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('Alkupäivä ei voi olla loppupäivän jälkeen.');
    fireEvent.change(from, { target: { value: '2025-12-30' } });
    expect(await screen.findByRole('alert')).toHaveTextContent('Aikaväli voi olla enintään 366 päivää.');
    expect(gateway.loadFigures.mock.calls.length).toBe(before);
    expect(screen.queryByRole('heading', { level: 2, name: 'Yhteenveto' })).not.toBeInTheDocument();

    fireEvent.change(from, { target: { value: '2026-01-01' } });
    expect(await screen.findByText('1.1.2026 – 31.12.2026')).toBeInTheDocument();
    await waitFor(() =>
      expect(asked(gateway)).toContainEqual({ from: '2025-01-01', to: '2025-12-31', clientId: null, serviceId: null }),
    );
    const compare = await screen.findByRole('group', { name: 'Käynnit' });
    expect(plain(compare)).toContain('Valittu jakso');
    expect(plain(compare)).toContain('Edellinen jakso');
  });

  it('keeps a half-typed year in a range field and reports only whole days', async () => {
    const gateway = stubGateway(() => figures());
    renderPage(gateway, '/raportit?jakso=vali&alku=2026-06-01&loppu=2026-07-31');
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    const from = screen.getByLabelText('Alkaen');
    const before = gateway.loadFigures.mock.calls.length;
    // A date field reports the year 2 while 2026 is being typed.
    fireEvent.change(from, { target: { value: '0002-05-15' } });
    expect(from).toHaveValue('0002-05-15');
    expect(screen.getByText('1.6.2026 – 31.7.2026')).toBeInTheDocument();
    expect(gateway.loadFigures.mock.calls.length).toBe(before);
    fireEvent.change(from, { target: { value: '2026-05-15' } });
    expect(await screen.findByText('15.5.2026 – 31.7.2026')).toBeInTheDocument();
    expect(from).toHaveValue('2026-05-15');
    await waitFor(() =>
      expect(asked(gateway)).toContainEqual({ from: '2026-05-15', to: '2026-07-31', clientId: null, serviceId: null }),
    );
    for (const query of asked(gateway)) {
      expect(query.from.startsWith('0002')).toBe(false);
    }

    // An unfinished date gives way to the saved day when the field is left.
    fireEvent.change(from, { target: { value: '0020-05-15' } });
    fireEvent.blur(from);
    expect(from).toHaveValue('2026-05-15');
    // A field left empty empties its end of the range.
    fireEvent.change(from, { target: { value: '' } });
    expect(screen.getByText('15.5.2026 – 31.7.2026')).toBeInTheDocument();
    fireEvent.blur(from);
    expect(await screen.findByRole('alert')).toHaveTextContent('Valitse aikavälin alku- ja loppupäivä.');
  });

  it('does not limit by a client and a service together while the backend cannot', async () => {
    const gateway = stubGateway(() => figures());
    renderPage(gateway, '/raportit?asiakas=6&palvelu=2');
    expect(
      await screen.findByText('Raporttia ei voi vielä rajata yhtä aikaa asiakkaan ja palvelun mukaan. Poista toinen rajaus.'),
    ).toBeInTheDocument();
    expect(gateway.loadFigures).not.toHaveBeenCalled();

    const combined = stubGateway(() => figures(), { combinedFilter: true });
    renderPage(combined, '/raportit?asiakas=6&palvelu=2');
    await waitFor(() => expect(asked(combined)[0]).toEqual({ from: '2026-12-01', to: '2026-12-31', clientId: 6, serviceId: 2 }));
  });

  it('shows a failure with a retry', async () => {
    let fail = true;
    const gateway = stubGateway(() => {
      if (fail) {
        throw new Error('down');
      }
      return figures({ completedVisitCount: 3 });
    });
    const user = userEvent.setup();
    renderPage(gateway);
    expect(await screen.findByRole('alert')).toHaveTextContent('Raportin lataaminen epäonnistui. Yritä myöhemmin uudelleen.');
    expect(screen.queryByRole('heading', { level: 2, name: 'Yhteenveto' })).not.toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole('button', { name: 'Yritä uudelleen' }));
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(plain(tile('Toteutuneet käynnit'))).toContain('3');
  });

  it('asks for no figures while the names cannot be loaded, and loads them again on retry', async () => {
    let fail = true;
    const gateway = stubGateway(() => figures({ completedVisitCount: 4 }), {
      loadOptions: vi.fn(async () => {
        if (fail) {
          throw new Error('down');
        }
        return OPTIONS;
      }),
    });
    const user = userEvent.setup();
    renderPage(gateway, '/raportit?asiakas=6');
    expect(await screen.findByRole('alert')).toHaveTextContent('Raportin lataaminen epäonnistui. Yritä myöhemmin uudelleen.');
    expect(gateway.loadFigures).not.toHaveBeenCalled();
    expect(screen.queryByRole('combobox', { name: 'Asiakas' })).not.toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole('button', { name: 'Yritä uudelleen' }));
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(screen.getByRole('combobox', { name: 'Asiakas' })).toHaveValue('Hilma Esimerkki');
    expect(asked(gateway)[0]).toEqual({ from: '2026-12-01', to: '2026-12-31', clientId: 6, serviceId: null });
  });

  it('never shows the answer of a period that was left before it came', async () => {
    // Each period answers only when the test says so; December answers last.
    const pending: Record<string, (value: ReportFigures) => void> = {};
    const gateway = stubGateway(
      (query) =>
        new Promise<ReportFigures>((resolve) => {
          pending[query.from] = resolve;
        }),
    );
    const user = userEvent.setup();
    renderPage(gateway);
    expect(screen.getByRole('status')).toHaveTextContent('Ladataan raporttia…');
    await user.click(screen.getByRole('button', { name: 'Edellinen kuukausi' }));
    await waitFor(() => expect(pending['2026-10-01']).toBeDefined());
    pending['2026-11-01'](figures({ completedVisitCount: 11 }));
    pending['2026-10-01'](figures({ completedVisitCount: 10 }));
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(screen.getByRole('button', { name: /Marraskuu 2026/ })).toBeInTheDocument();
    pending['2026-12-01'](figures({ completedVisitCount: 99 }));
    await waitFor(() => expect(plain(tile('Toteutuneet käynnit'))).toContain('11suunniteltu 0 · peruttu 0Edellinen kuukausi: 10 (+1)'));
    expect(plain(tile('Toteutuneet käynnit'))).not.toContain('99');
  });

  it('keeps the Excel export honest while no export is available', async () => {
    const gateway = stubGateway(() => figures());
    const user = userEvent.setup();
    renderPage(gateway);
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    const button = screen.getByRole('button', { name: 'Vie Exceliin' });
    expect(button).toHaveAttribute('aria-disabled', 'true');
    expect(button).toHaveAccessibleDescription('Ei vielä käytettävissä');
    await user.click(button);
    const message = screen.getByText('Excel-vienti ei ole vielä käytettävissä. Tiedostoa ei muodostettu.');
    expect(message.closest('[role="status"]')).not.toBeNull();
    expect(screen.queryByText(/muodostettiin/)).not.toBeInTheDocument();
  });

  it('saves the file the backend makes once per click and tells when it fails', async () => {
    const createObjectURL = vi.fn(() => 'blob:report');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }));
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    const timers = vi.spyOn(window, 'setTimeout');
    let resolveFile: (value: { fileName: string; content: Blob }) => void = () => undefined;
    const exportReport = vi.fn(
      () =>
        new Promise<{ fileName: string; content: Blob }>((resolve) => {
          resolveFile = resolve;
        }),
    );
    const gateway = stubGateway(() => figures(), { exportReport });
    const user = userEvent.setup();
    renderPage(gateway, '/raportit?asiakas=7');
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    const button = screen.getByRole('button', { name: 'Vie Exceliin' });
    expect(button).toHaveAttribute('aria-disabled', 'false');
    expect(screen.queryByText('Ei vielä käytettävissä')).not.toBeInTheDocument();
    await user.dblClick(button);
    expect(exportReport).toHaveBeenCalledTimes(1);
    expect(exportReport).toHaveBeenCalledWith({ from: '2026-12-01', to: '2026-12-31', clientId: 7, serviceId: null });
    resolveFile({ fileName: 'raportti.xlsx', content: new Blob(['synthetic']) });
    expect(await screen.findByText('Excel-tiedosto raportti.xlsx muodostettiin.')).toBeInTheDocument();
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    expect(document.querySelector('a[download]')).toBeNull();
    // The file stays readable while the browser saves it, and is released afterwards.
    expect(revokeObjectURL).not.toHaveBeenCalled();
    let release: (() => void) | null = null;
    for (const call of timers.mock.calls) {
      if (call[1] === FILE_KEPT_MS) {
        release = call[0] as () => void;
      }
    }
    expect(release).not.toBeNull();
    if (release) {
      release();
    }
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:report');

    exportReport.mockImplementationOnce(() => Promise.reject(new Error('down')));
    await user.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Excel-tiedoston muodostaminen epäonnistui. Yritä uudelleen.');
    expect(click).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });

  it('shows the kilometres by how they were measured once the backend gives them', async () => {
    const gateway = stubGateway(() =>
      figures({
        distanceHundredths: 1650,
        distanceSources: { gpsHundredths: 1000, manualHundredths: 450, templateHundredths: 200 },
      }),
    );
    renderPage(gateway);
    await screen.findByRole('heading', { level: 2, name: 'Yhteenveto' });
    expect(plain(tile('Kilometrit'))).toContain('GPS 10 km · käsin 4,5 km · reittipohja 2 km');
  });
});

describe('Raportit in the app', () => {
  it('opens from the sidebar with the synthetic preview figures and limits them by a client chosen with the keyboard', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/etusivu']}>
        <AppRoutes />
      </MemoryRouter>,
    );
    const sidebar = screen.getByRole('navigation', { name: 'Päänavigaatio' });
    await user.click(within(sidebar).getByRole('button', { name: 'Raportit' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Raportit' })).toBeInTheDocument();
    expect(within(sidebar).getByRole('button', { name: 'Raportit' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByText(/Toiminto 'Raportit'/)).not.toBeInTheDocument();
    expect(await screen.findByText('Esikatselu: luvut ovat synteettistä esimerkkidataa.')).toBeInTheDocument();
    expect(plain(tile('Kulut'))).not.toContain('Ei eritelty');

    const client = screen.getByRole('combobox', { name: 'Asiakas' });
    await user.click(client);
    await user.keyboard('Hilma');
    await user.keyboard('{ArrowDown}{Enter}');
    await waitFor(() => expect(client).toHaveValue('Hilma Esimerkki'));
    await waitFor(() => expect(plain(tile('Kulut'))).toContain('Ei eritelty'));
    expect(plain(tile('Palvelutulo − kulut'))).toContain('Ei laskettavissa');
    expect(screen.getByRole('button', { name: 'Vie Exceliin' })).toHaveAttribute('aria-disabled', 'true');
  });
});
