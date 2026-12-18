import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { VisitCalendarGateway } from '../../src/features/calendar/calendarGateway';
import { VisitsPage } from '../../src/features/calendar/VisitsPage';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import { previewVisitCalendarGateway } from '../../src/mocks/visitFixtures';
import type { VisitRange, VisitRecord } from '../../src/types/visitRecord';

// Synthetic names only.
const OPTIONS = {
  clients: [{ id: 4, name: 'Testi Asiakas', archived: false }],
  services: [{ id: 2, name: 'Kauppa-asiointi', archived: false }],
};

function searchVisit(id: number, day: string): VisitRecord {
  return {
    id,
    clientId: 4,
    serviceId: 2,
    status: 'planned',
    plannedWeek: null,
    plannedDate: day,
    plannedAt: `${day}T08:00:00Z`,
    plannedDurationMinutes: 60,
    startedAt: null,
    endedAt: null,
    completedDate: null,
    price: '45.00',
    distanceKm: null,
    expensesCents: null,
    priority: null,
    description: null,
    note: null,
    unavailableFields: ['priority', 'description', 'note'],
  };
}

function httpGateway(loadVisits: (range: VisitRange) => Promise<VisitRecord[]>): VisitCalendarGateway {
  return {
    isPreview: false,
    loadsEveryVisit: false,
    loadVisits: vi.fn(loadVisits),
    loadVisit: vi.fn(async () => null),
    loadOptions: vi.fn(async () => OPTIONS),
    updateVisit: null,
    cancelVisit: null,
    deleteVisit: null,
  };
}

function TestLayout() {
  return <Outlet context={{ notify: () => {} }} />;
}

function renderCalendar(gateway: VisitCalendarGateway, address: string, isCompact = false) {
  vi.stubGlobal('matchMedia', () => ({
    matches: isCompact,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  return render(
    <MemoryRouter initialEntries={[address]}>
      <Routes>
        <Route element={<TestLayout />}>
          <Route path="/kaynnit" element={<VisitsPage gateway={gateway} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

// The client names are also in the closed, hidden list of the client filter, so a visit is
// looked for as a visit card of the calendar, never as bare text.
function findVisitCard(clientName: string) {
  return screen.findByRole('article', { name: new RegExp(`^${clientName},`) });
}

async function waitForVisits() {
  await waitFor(() => {
    expect(screen.queryByText('Ladataan käyntejä…')).not.toBeInTheDocument();
  });
}

function rangesOf(gateway: VisitCalendarGateway): VisitRange[] {
  const ranges: VisitRange[] = [];
  for (const call of vi.mocked(gateway.loadVisits).mock.calls) {
    ranges.push(call[0]);
  }
  return ranges;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('VisitsPage with a real data source', () => {
  it('loads the shown week and the next week when the period changes', async () => {
    const gateway = httpGateway(async (range) => [searchVisit(1, range.from)]);
    const user = userEvent.setup();

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16');

    expect(await findVisitCard('Testi Asiakas')).toBeInTheDocument();
    expect(rangesOf(gateway)[0]).toEqual({ from: '2026-12-14', to: '2026-12-20' });

    await user.click(screen.getByRole('button', { name: /Seuraava/ }));

    await waitFor(() => {
      expect(rangesOf(gateway)).toContainEqual({ from: '2026-12-21', to: '2026-12-27' });
    });
    expect(gateway.loadOptions).toHaveBeenCalledTimes(1);
  });

  it('loads the whole month grid, from the Monday before to the Sunday after', async () => {
    const gateway = httpGateway(async () => []);

    renderCalendar(gateway, '/kaynnit?nakyma=kuukausi&pvm=2027-01-01');

    await waitFor(() => {
      expect(rangesOf(gateway)[0]).toEqual({ from: '2026-12-28', to: '2027-01-31' });
    });
  });

  it('loads the whole year in the year view', async () => {
    const gateway = httpGateway(async () => []);

    renderCalendar(gateway, '/kaynnit?nakyma=vuosi&pvm=2028-05-01');

    await waitFor(() => {
      expect(rangesOf(gateway)[0]).toEqual({ from: '2028-01-01', to: '2028-12-31' });
    });
  });

  it('never shows an older period that answers after a newer one', async () => {
    // Every request waits until the test answers it, so the order of the answers is fixed here.
    const answers = new Map<string, (visits: VisitRecord[]) => void>();
    const gateway = httpGateway((range) => {
      return new Promise<VisitRecord[]>((resolve) => {
        answers.set(range.from, resolve);
      });
    });
    function answer(from: string, visits: VisitRecord[]) {
      const resolve = answers.get(from);
      if (!resolve) {
        throw new Error(`No request for ${from}`);
      }
      resolve(visits);
    }
    const user = userEvent.setup();

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16');

    // The names have loaded and the first week is still being asked for.
    const next = await screen.findByRole('button', { name: /Seuraava/ });
    expect(rangesOf(gateway)).toEqual([{ from: '2026-12-14', to: '2026-12-20' }]);
    expect(screen.getByText('Ladataan käyntejä…')).toBeInTheDocument();
    expect(screen.queryAllByRole('article')).toHaveLength(0);

    await user.click(next);
    await waitFor(() => {
      expect(rangesOf(gateway)).toHaveLength(2);
    });
    expect(rangesOf(gateway)[1]).toEqual({ from: '2026-12-21', to: '2026-12-27' });
    // Leaving the first week aborts its remaining pages.
    expect(vi.mocked(gateway.loadVisits).mock.calls[0][1]?.aborted).toBe(true);

    // The newer week answers first.
    await act(async () => {
      answer('2026-12-21', [searchVisit(2, '2026-12-21')]);
    });
    expect(await findVisitCard('Testi Asiakas')).toBeInTheDocument();

    // The older week answers last, with a visit of another client.
    await act(async () => {
      answer('2026-12-14', [{ ...searchVisit(1, '2026-12-14'), clientId: 99 }]);
    });

    expect(screen.queryByText('Tuntematon asiakas')).not.toBeInTheDocument();
    expect(screen.queryByText('Ladataan käyntejä…')).not.toBeInTheDocument();
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.getByRole('article', { name: /^Testi Asiakas,/ })).toBeInTheDocument();
    expect(gateway.loadVisits).toHaveBeenCalledTimes(2);
  });

  it('shows an empty week without example visits', async () => {
    const gateway = httpGateway(async () => []);

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16');

    expect(await screen.findByRole('button', { name: /Seuraava/ })).toBeInTheDocument();
    await waitForVisits();
    // No visit card at all: neither a visit of the source nor an example visit of the preview.
    expect(screen.queryAllByRole('article')).toHaveLength(0);
    expect(screen.queryByText(/Hilma Virtanen/)).not.toBeInTheDocument();
    expect(gateway.loadVisits).toHaveBeenCalledTimes(1);
  });

  it('shows a load error and loads again from the retry button', async () => {
    let calls = 0;
    const gateway = httpGateway(async (range) => {
      calls += 1;
      if (calls === 1) {
        throw new VisitGatewayError('unavailable');
      }
      return [searchVisit(1, range.from)];
    });
    const user = userEvent.setup();

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16');

    expect(await screen.findByText('Palvelu ei ole juuri nyt käytettävissä. Yritä myöhemmin uudelleen.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Yritä uudelleen' }));
    expect(await findVisitCard('Testi Asiakas')).toBeInTheDocument();
  });

  it('tells when the user may not see the visits', async () => {
    const gateway = httpGateway(async () => {
      throw new VisitGatewayError('forbidden');
    });

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16');

    expect(await screen.findByText('Sinulla ei ole oikeutta tähän toimintoon.')).toBeInTheDocument();
    // The error replaces the whole calendar, the filters with their client names included.
    expect(screen.queryByText('Testi Asiakas')).not.toBeInTheDocument();
    expect(screen.queryAllByRole('article')).toHaveLength(0);
  });

  it('shows the visit without edit or cancel and marks missing fields as not available', async () => {
    const gateway = httpGateway(async () => [searchVisit(1, '2026-12-16')]);

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16&kaynti=1');

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Kiireellisyys').nextSibling).toHaveTextContent('Ei saatavilla');
    expect(within(dialog).getByText('Työn kuvaus').nextSibling).toHaveTextContent('Ei saatavilla');
    expect(within(dialog).getByText('Muistiinpanot').nextSibling).toHaveTextContent('Ei saatavilla');
    expect(within(dialog).queryByRole('button', { name: 'Muokkaa' })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Peru käynti' })).not.toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Kopioi uudeksi' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Muokkaa:/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Peru:/ })).not.toBeInTheDocument();
  });

  it('limits an open search to a year around today and says so', async () => {
    const gateway = httpGateway(async () => []);

    renderCalendar(gateway, '/kaynnit?asiakas=4');

    expect(await screen.findByText(/Haku kattaa päivät/)).toBeInTheDocument();
    const [range] = rangesOf(gateway);
    const days = (Date.parse(range.to) - Date.parse(range.from)) / 86400000;
    expect(days).toBe(730);
  });

  it('works on a phone layout too', async () => {
    const gateway = httpGateway(async (range) => [searchVisit(1, range.from)]);

    renderCalendar(gateway, '/kaynnit?pvm=2026-12-16', true);

    expect(await screen.findByRole('button', { name: /^Haku/ })).toBeInTheDocument();
    const user = userEvent.setup();
    const monday = await within(
      screen.getByRole('group', { name: 'Viikon päivät' })
    ).findByRole('button', { name: /14\.12.*1 käynti/ });

    await user.click(monday);
    expect(monday).toHaveAttribute('aria-pressed', 'true');
    expect(await findVisitCard('Testi Asiakas')).toBeInTheDocument();
    expect(rangesOf(gateway)[0]).toEqual({ from: '2026-12-14', to: '2026-12-20' });
    expect(screen.queryByRole('button', { name: /^Muokkaa:/ })).not.toBeInTheDocument();
  });
});

describe('VisitsPage with the preview data', () => {
  it('still loads once and offers editing and cancelling', async () => {
    const loadVisits = vi.spyOn(previewVisitCalendarGateway, 'loadVisits');
    const user = userEvent.setup();

    renderCalendar(previewVisitCalendarGateway, '/kaynnit');

    expect((await screen.findAllByRole('button', { name: /^Muokkaa:/ })).length).toBeGreaterThan(0);
    await user.click(screen.getByRole('button', { name: /Seuraava/ }));
    expect(loadVisits).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Haku kattaa päivät/)).not.toBeInTheDocument();
    loadVisits.mockRestore();
  });
});
