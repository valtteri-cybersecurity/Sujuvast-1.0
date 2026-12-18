import { afterEach, describe, expect, it, vi } from 'vitest';
import { MAXIMUM_WINDOWS, PAGE_SIZE, createHttpVisitCalendarGateway, searchWindows } from '../../src/api/calendarApi';
import { visitDay, visitsInPeriod } from '../../src/features/calendar/calendarRules';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';

// Synthetic rows only. The ids and names are not real people.
function searchRow(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    client_id: 4,
    service_id: 2,
    status: 'planned',
    planned_week: null,
    visit_date: '2026-12-14',
    planned_at: '2026-12-14T08:00:00Z',
    started_at: null,
    ended_at: null,
    price: '45.00',
    distance_km: null,
    planned_duration_minutes: 60,
    duration_minutes: null,
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function searchOf(url: string): URLSearchParams {
  return new URL(url, 'http://localhost').searchParams;
}

/** A backend that holds the given rows and answers the visit search page by page. */
function stubSearch(rowsOf: (from: string, to: string) => unknown[]) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith('/api/v1/visits?')) {
      const search = searchOf(url);
      const rows = rowsOf(search.get('start_date') || '', search.get('end_date') || '');
      const offset = Number(search.get('offset'));
      const limit = Number(search.get('limit'));
      return jsonResponse(rows.slice(offset, offset + limit));
    }
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function visitCalls(fetchMock: { mock: { calls: unknown[][] } }): URLSearchParams[] {
  const calls: URLSearchParams[] = [];
  for (const call of fetchMock.mock.calls) {
    const url = String(call[0]);
    if (url.startsWith('/api/v1/visits?')) {
      calls.push(searchOf(url));
    }
  }
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('searchWindows', () => {
  it('keeps a range of up to 366 days in one window', () => {
    expect(searchWindows({ from: '2028-01-01', to: '2028-12-31' })).toEqual([{ from: '2028-01-01', to: '2028-12-31' }]);
    expect(searchWindows({ from: '2026-12-14', to: '2026-12-20' })).toEqual([{ from: '2026-12-14', to: '2026-12-20' }]);
  });

  it('ends at the last day of the calendar', () => {
    expect(searchWindows({ from: '9999-01-01', to: '9999-12-31' })).toEqual([{ from: '9999-01-01', to: '9999-12-31' }]);
    expect(searchWindows({ from: '9998-06-01', to: '9999-12-31' })).toEqual([
      { from: '9998-06-01', to: '9999-06-01' },
      { from: '9999-06-02', to: '9999-12-31' },
    ]);
  });

  it('splits a longer range into windows of at most 366 days without gaps', () => {
    const windows = searchWindows({ from: '2025-12-12', to: '2027-12-12' });
    expect(windows).toEqual([
      { from: '2025-12-12', to: '2026-12-12' },
      { from: '2026-12-13', to: '2027-12-12' },
    ]);
  });
});

describe('HTTP calendar gateway', () => {
  it('loads only the asked week, oldest first, with the organization header', async () => {
    const fetchMock = stubSearch(() => [searchRow(1)]);
    const gateway = createHttpVisitCalendarGateway(7);

    const visits = await gateway.loadVisits({ from: '2026-12-14', to: '2026-12-20' });

    expect(visits).toHaveLength(1);
    const calls = visitCalls(fetchMock);
    expect(calls).toHaveLength(1);
    expect(calls[0].get('start_date')).toBe('2026-12-14');
    expect(calls[0].get('end_date')).toBe('2026-12-20');
    expect(calls[0].get('sort')).toBe('oldest');
    expect(calls[0].get('limit')).toBe(String(PAGE_SIZE));
    expect(calls[0].get('offset')).toBe('0');
    const init = (fetchMock.mock.calls[0] as unknown[])[1] as RequestInit;
    expect(new Headers(init.headers).get('X-Organization-Id')).toBe('7');
    expect(gateway.isPreview).toBe(false);
    expect(gateway.loadsEveryVisit).toBe(false);
  });

  it('loads every page of a period with more than 100 visits, each once', async () => {
    const rows: unknown[] = [];
    for (let id = 1; id <= 250; id += 1) {
      rows.push(searchRow(id));
    }
    const fetchMock = stubSearch(() => rows);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-11-30', to: '2027-01-10' });

    expect(visits).toHaveLength(250);
    const ids = new Set<number>();
    for (const visit of visits) {
      ids.add(visit.id);
    }
    expect(ids.size).toBe(250);
    const offsets: string[] = [];
    for (const call of visitCalls(fetchMock)) {
      offsets.push(call.get('offset') || '');
    }
    expect(offsets).toEqual(['0', '100', '200']);
  });

  it('asks for one more page when the last full page ends the period', async () => {
    const rows: unknown[] = [];
    for (let id = 1; id <= 200; id += 1) {
      rows.push(searchRow(id));
    }
    const fetchMock = stubSearch(() => rows);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-01', to: '2026-12-31' });

    expect(visits).toHaveLength(200);
    expect(visitCalls(fetchMock)).toHaveLength(3);
  });

  it('drops a visit that a moving page gives twice', async () => {
    const pages = [[], []] as unknown[][];
    for (let id = 1; id <= 100; id += 1) {
      pages[0].push(searchRow(id));
    }
    // The second page starts with the last visit of the first one.
    pages[1].push(searchRow(100));
    pages[1].push(searchRow(101));
    const fetchMock = vi.fn(async (url: string) => {
      const offset = Number(searchOf(url).get('offset'));
      return jsonResponse(pages[offset / 100]);
    });
    vi.stubGlobal('fetch', fetchMock);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-01', to: '2026-12-31' });

    expect(visits).toHaveLength(101);
  });

  it('splits a search over 366 days and gives a week-only plan of both windows once', async () => {
    const weekPlan = searchRow(9, { planned_week: '2026-12-07', visit_date: null, planned_at: null });
    const fetchMock = stubSearch((from) => {
      if (from === '2025-12-12') {
        return [searchRow(1, { visit_date: '2026-01-05' }), weekPlan];
      }
      return [weekPlan, searchRow(2, { visit_date: '2027-06-01' })];
    });

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2025-12-12', to: '2027-12-12' });

    const ids: number[] = [];
    for (const visit of visits) {
      ids.push(visit.id);
    }
    expect(ids.sort()).toEqual([1, 2, 9]);
    const calls = visitCalls(fetchMock);
    expect(calls).toHaveLength(2);
    expect(calls[0].get('end_date')).toBe('2026-12-12');
    expect(calls[1].get('start_date')).toBe('2026-12-13');
  });

  it('loads a month grid across the turn of the year', async () => {
    const fetchMock = stubSearch(() => [
      searchRow(1, { visit_date: '2026-12-31', planned_at: '2026-12-31T21:30:00Z' }),
      searchRow(2, { visit_date: '2027-01-03', planned_at: null }),
    ]);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-11-30', to: '2027-01-03' });

    const calls = visitCalls(fetchMock);
    expect(calls[0].get('start_date')).toBe('2026-11-30');
    expect(calls[0].get('end_date')).toBe('2027-01-03');
    expect(visitsInPeriod(visits, '2026-12-01', '2026-12-31')).toHaveLength(1);
    expect(visitsInPeriod(visits, '2027-01-01', '2027-01-31')).toHaveLength(1);
    // 21:30 UTC on 31 December is 23:30 in Helsinki, still the last day of the year.
    expect(visitDay(visits[0])).toBe('2026-12-31');
    expect(visitDay(visits[1])).toBe('2027-01-03');
  });

  it('places a planned visit by its Helsinki time and a completed one by its start', async () => {
    stubSearch(() => [
      searchRow(1, { visit_date: null, planned_at: '2027-03-27T22:30:00Z' }),
      searchRow(2, {
        status: 'completed',
        visit_date: '2026-10-25',
        planned_at: null,
        started_at: '2026-10-24T21:15:00Z',
        ended_at: '2026-10-24T22:15:00Z',
      }),
    ]);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-10-19', to: '2027-04-04' });

    // Summer time starts on 28 March 2027 and ends on 25 October 2026 in Finland.
    expect(visitDay(visits[0])).toBe('2027-03-28');
    expect(visitDay(visits[1])).toBe('2026-10-25');
  });

  it('refuses a range of more periods than the calendar needs without a request', async () => {
    const fetchMock = stubSearch(() => []);

    const gateway = createHttpVisitCalendarGateway(7);

    await expect(gateway.loadVisits({ from: '1900-01-01', to: '9999-12-31' })).rejects.toMatchObject({ kind: 'invalid' });
    await expect(gateway.loadVisits({ from: '9990-01-01', to: '9999-12-31' })).rejects.toMatchObject({ kind: 'invalid' });
    await expect(gateway.loadVisits({ from: '2025-01-01', to: '2028-01-04' })).rejects.toMatchObject({ kind: 'invalid' });
    expect(fetchMock).not.toHaveBeenCalled();
    await gateway.loadVisits({ from: '2025-01-01', to: '2028-01-02' });
    expect(visitCalls(fetchMock)).toHaveLength(3);
    expect(searchWindows({ from: '2025-01-01', to: '2028-01-02' }).length).toBeLessThanOrEqual(MAXIMUM_WINDOWS);
  });

  it('stops asking for pages once the load is aborted', async () => {
    const controller = new AbortController();
    const fetchMock = vi.fn(async () => {
      controller.abort();
      const rows: unknown[] = [];
      for (let id = 1; id <= PAGE_SIZE; id += 1) {
        rows.push(searchRow(id));
      }
      return jsonResponse(rows);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-01', to: '2026-12-31' }, controller.signal),
    ).rejects.toBeInstanceOf(VisitGatewayError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('places a completed visit on the completed day the backend gives, before its start', async () => {
    stubSearch(() => [
      searchRow(4, {
        status: 'completed',
        visit_date: '2026-12-16',
        planned_at: null,
        started_at: '2026-12-15T10:00:00Z',
        ended_at: '2026-12-15T11:00:00Z',
      }),
    ]);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-14', to: '2026-12-20' });

    expect(visitDay(visits[0])).toBe('2026-12-16');
  });

  it('places a completed visit without times on the day the backend gives', async () => {
    stubSearch(() => [searchRow(3, { status: 'completed', visit_date: '2026-12-15', planned_at: null })]);

    const visits = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-14', to: '2026-12-20' });

    expect(visits[0].plannedDate).toBeNull();
    expect(visits[0].completedDate).toBe('2026-12-15');
    expect(visitDay(visits[0])).toBe('2026-12-15');
  });

  it('marks the fields the search does not give as unavailable, without inventing them', async () => {
    stubSearch(() => [searchRow(1)]);

    const [visit] = await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-14', to: '2026-12-20' });

    expect(visit.priority).toBeNull();
    expect(visit.description).toBeNull();
    expect(visit.note).toBeNull();
    expect(visit.expensesCents).toBeNull();
    expect(visit.unavailableFields).toEqual(['priority', 'description', 'note']);
  });

  it('gives an empty list for an empty period', async () => {
    stubSearch(() => []);

    expect(await createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-14', to: '2026-12-20' })).toEqual([]);
  });

  it('fails instead of showing part of a period past the largest offset', async () => {
    const fetchMock = vi.fn(async () => {
      const rows: unknown[] = [];
      for (let id = 1; id <= PAGE_SIZE; id += 1) {
        rows.push(searchRow(id));
      }
      return jsonResponse(rows);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpVisitCalendarGateway(7).loadVisits({ from: '2026-12-01', to: '2026-12-31' }),
    ).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock).toHaveBeenCalledTimes(101);
  });

  it('refuses a malformed row and a reversed range', async () => {
    stubSearch(() => [searchRow(1, { status: 'lost' })]);
    const gateway = createHttpVisitCalendarGateway(7);

    await expect(gateway.loadVisits({ from: '2026-12-14', to: '2026-12-20' })).rejects.toMatchObject({
      kind: 'unavailable',
    });
    await expect(gateway.loadVisits({ from: '2026-12-20', to: '2026-12-14' })).rejects.toMatchObject({ kind: 'invalid' });
  });

  it('maps a network failure, a refused session and a missing permission', async () => {
    const gateway = createHttpVisitCalendarGateway(7);
    const range = { from: '2026-12-14', to: '2026-12-20' };

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(gateway.loadVisits(range)).rejects.toMatchObject({ kind: 'unavailable' });

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ detail: 'Not authenticated' }, 401)));
    await expect(gateway.loadVisits(range)).rejects.toMatchObject({ kind: 'unauthorized' });

    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ detail: 'Forbidden' }, 403)));
    await expect(gateway.loadVisits(range)).rejects.toBeInstanceOf(VisitGatewayError);
    await expect(gateway.loadVisits(range)).rejects.toMatchObject({ kind: 'forbidden' });
  });

  it('reads one visit by id with its priority and work description, but no notes', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/visits/5') {
        return jsonResponse({
          id: 5,
          client_id: 4,
          service_id: 2,
          priority: 1,
          planned_week: null,
          planned_date: '2026-12-16',
          planned_at: null,
          planned_duration_minutes: 30,
          description: 'Synteettinen kuvaus',
          price: '20.00',
          status: 'planned',
          completed_date: null,
          duration_minutes: null,
          started_at: null,
          ended_at: null,
          distance_km: null,
        });
      }
      return jsonResponse({ detail: 'Not found' }, 404);
    });
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpVisitCalendarGateway(7);

    const visit = await gateway.loadVisit(5);

    expect(visit?.priority).toBe(1);
    expect(visit?.description).toBe('Synteettinen kuvaus');
    expect(visit?.plannedDate).toBe('2026-12-16');
    expect(visit?.unavailableFields).toEqual(['note']);
    expect(await gateway.loadVisit(6)).toBeNull();
    expect(await gateway.loadVisit(-1)).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('offers supported visit changes but no delete', () => {
    const gateway = createHttpVisitCalendarGateway(7);

    expect(gateway.updateVisit).toBeTypeOf('function');
    expect(gateway.cancelVisit).toBeTypeOf('function');
    expect(gateway.deleteVisit).toBeNull();
  });

  it('keeps only the id and the name of clients and services', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
          return jsonResponse([{ id: 4, nickname: 'Pihlaja', archived: true }]);
        }
        return jsonResponse([{ id: 2, name: 'Kauppa-asiointi', default_hourly_rate: null }]);
      }),
    );

    const options = await createHttpVisitCalendarGateway(7).loadOptions();

    expect(options.clients).toEqual([{ id: 4, name: 'Pihlaja', archived: true }]);
    expect(options.services).toEqual([{ id: 2, name: 'Kauppa-asiointi', archived: false }]);
  });

  it('loads Alias calendar clients beyond the first page', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return jsonResponse(Array.from({ length: 50 }, (_, index) => ({
          id: index + 1,
          nickname: `Asiakas ${index + 1}`,
          archived: false,
        })));
      }
      if (url === '/api/v1/alias-clients?after_id=50&limit=50') {
        return jsonResponse([
          { id: 51, nickname: 'Arkistoitu', archived: true },
        ]);
      }
      if (url === '/api/v1/services') {
        return jsonResponse([]);
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const options = await createHttpVisitCalendarGateway(7).loadOptions();
    expect(options.clients).toHaveLength(51);
    expect(options.clients[50]).toEqual({
      id: 51, name: 'Arkistoitu', archived: true,
    });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/alias-clients?after_id=0&limit=50',
      '/api/v1/alias-clients?after_id=50&limit=50',
      '/api/v1/services',
    ]);
  });
});
