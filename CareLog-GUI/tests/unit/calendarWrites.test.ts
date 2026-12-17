import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpCalendarGateway } from '../../src/api/calendarApi';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';

const RANGE = { from: '2025-12-14', to: '2027-12-15' };

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function searchRow(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    client_id: 2,
    service_id: 3,
    status: 'planned',
    planned_week: '2026-12-14',
    visit_date: '2026-12-15',
    planned_at: '2026-12-15T08:00:00Z',
    started_at: null,
    ended_at: null,
    price: '32.00',
    distance_km: null,
    planned_duration_minutes: 60,
    duration_minutes: null,
    ...overrides,
  };
}

interface Routes {
  past?: unknown[];
  coming?: unknown[];
  planned?: unknown[];
}

function stubBackend(routes: Routes) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    void init;
    if (url.startsWith('/api/v1/visits?')) {
      const query = new URLSearchParams(url.split('?')[1]);
      if (query.get('start_date') === '2025-12-14') {
        return jsonResponse(routes.past ?? []);
      }
      return jsonResponse(routes.coming ?? []);
    }
    const detail = /^\/api\/v1\/visits\/(\d+)$/.exec(url);
    if (detail && (!init?.method || init.method === 'GET')) {
      const row = [...(routes.past ?? []), ...(routes.coming ?? [])]
        .map((item) => item as Record<string, unknown>)
        .find((item) => item.id === Number(detail[1]));
      if (!row) {
        return jsonResponse({}, 404);
      }
      const plan = (routes.planned ?? [])
        .map((item) => item as Record<string, unknown>)
        .find((item) => item.id === row.id);
      return jsonResponse({
        ...row,
        planned_date: row.visit_date,
        completed_date: row.status === 'completed' ? row.visit_date : null,
        priority: 2,
        description: null,
        ...plan,
      });
    }
    if (url === '/api/v1/visits/planned') {
      return jsonResponse(routes.planned ?? []);
    }
    return new Response(null, { status: 204 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP calendar gateway', () => {
  it('reads one year back and one year ahead within the search limits', async () => {
    const fetchMock = stubBackend({});
    await createHttpCalendarGateway(5).loadVisits(RANGE);

    const searches = [];
    for (const call of fetchMock.mock.calls) {
      const url = call[0];
      if (url.startsWith('/api/v1/visits?')) {
        searches.push(Object.fromEntries(new URLSearchParams(url.split('?')[1])));
      }
      expect(call[1]?.headers).toMatchObject({ 'X-Organization-Id': '5' });
    }
    expect(searches).toEqual([
      { start_date: '2025-12-14', end_date: '2026-12-14', sort: 'oldest', limit: '100', offset: '0' },
      { start_date: '2026-12-15', end_date: '2027-12-15', sort: 'oldest', limit: '100', offset: '0' },
    ]);
  });

  it('maps rows once and marks unavailable plan fields', async () => {
    stubBackend({
      past: [searchRow({ id: 1 }), searchRow({ id: 2, status: 'completed', visit_date: '2026-12-01', started_at: '2026-12-01T08:00:00Z', ended_at: '2026-12-01T09:00:00Z' })],
      coming: [searchRow({ id: 1 })],
      planned: [{ id: 1, priority: 1, description: 'Kauppa' }],
    });

    const visits = await createHttpCalendarGateway(5).loadVisits(RANGE);

    expect(visits).toHaveLength(2);
    const planned = visits.find((visit) => visit.id === 1);
    expect(planned).toMatchObject({ plannedDate: '2026-12-15', priority: null, description: null, price: '32.00', note: null });
    const completed = visits.find((visit) => visit.id === 2);
    expect(completed).toMatchObject({ status: 'completed', plannedDate: null, startedAt: '2026-12-01T08:00:00Z' });
  });

  it('pages through the search and fails rather than show a partial calendar', async () => {
    const page: Record<string, unknown>[] = [];
    for (let index = 1; index <= 100; index += 1) {
      page.push(searchRow({ id: index }));
    }
    const fetchMock = vi.fn(async (url: string) => {
      if (url.startsWith('/api/v1/visits?')) {
        return jsonResponse(page);
      }
      return jsonResponse([]);
    });
    vi.stubGlobal('fetch', fetchMock);

    const error = await createHttpCalendarGateway(5).loadVisits(RANGE).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(VisitGatewayError);
    expect((error as VisitGatewayError).kind).toBe('unavailable');
    const offsets = new Set<string>();
    for (const call of fetchMock.mock.calls) {
      const query = new URLSearchParams(call[0].split('?')[1] ?? '');
      offsets.add(query.get('offset') ?? '');
    }
    expect(offsets.has('10000')).toBe(true);
    expect(offsets.has('10100')).toBe(false);
  });

  it('refuses a broken row', async () => {
    stubBackend({ past: [searchRow({ id: 'x' })] });
    await expect(createHttpCalendarGateway(5).loadVisits(RANGE)).rejects.toBeInstanceOf(VisitGatewayError);
    stubBackend({ past: [searchRow({ status: 'deleted' })] });
    await expect(createHttpCalendarGateway(5).loadVisits(RANGE)).rejects.toBeInstanceOf(VisitGatewayError);
  });

  it('names the clients by nickname of the 1.0 profile', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return jsonResponse([{ id: 2, nickname: 'Pihlaja', archived: true, first_name: 'X' }]);
      }
      return jsonResponse([{ id: 3, name: 'Siivous', default_hourly_rate: null }]);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpCalendarGateway(5).loadOptions()).resolves.toEqual({
      clients: [{ id: 2, name: 'Pihlaja', archived: true }],
      services: [{ id: 3, name: 'Siivous', archived: false }],
    });
  });

  it('patches only the plan fields of a planned visit with the CSRF token', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token');
    const fetchMock = stubBackend({ past: [searchRow()], planned: [{ id: 1, priority: 2, description: null }] });
    const gateway = createHttpCalendarGateway(5);
    await gateway.loadVisits(RANGE);
    fetchMock.mockClear();

    await gateway.updateVisit!(1, {
      clientId: 2,
      serviceId: 4,
      plannedDate: '2026-12-16',
      plannedWeek: '2026-12-14',
      plannedAt: null,
      plannedDurationMinutes: null,
      price: '32',
      priority: 1,
      description: '  ',
      note: null,
    });

    const writes = fetchMock.mock.calls.filter((call) => call[1]?.method === 'PATCH');
    expect(writes).toHaveLength(1);
    const [url, init] = writes[0];
    expect(url).toBe('/api/v1/visits/1');
    expect(init?.method).toBe('PATCH');
    expect(init?.headers).toMatchObject({ 'X-Organization-Id': '5', 'X-CSRF-Token': 'token' });
    expect(JSON.parse(String(init?.body))).toEqual({
      service_id: 4,
      planned_date: '2026-12-16',
      planned_week: '2026-12-14',
      planned_at: null,
      planned_duration_minutes: null,
      priority: 1,
      description: null,
    });
  });

  it('refuses a change the backend cannot save before sending anything', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token');
    const fetchMock = stubBackend({
      past: [searchRow(), searchRow({ id: 2, status: 'completed', started_at: '2026-12-01T08:00:00Z', ended_at: '2026-12-01T09:00:00Z' })],
    });
    const gateway = createHttpCalendarGateway(5);
    await gateway.loadVisits(RANGE);
    fetchMock.mockClear();

    const refused = [
      [1, { clientId: 9 }],
      [1, { price: '40.00' }],
      [1, { note: 'Uusi muistiinpano' }],
      [2, { startedAt: '2026-12-01T07:00:00Z' }],
      [2, { endedAt: null }],
    ] as const;
    for (const [visitId, changes] of refused) {
      const error = await gateway.updateVisit!(visitId, changes).catch((caught: unknown) => caught);
      expect((error as VisitGatewayError).kind).toBe('invalid');
    }
    expect(fetchMock.mock.calls.filter((call) => call[1]?.method === 'PATCH')).toHaveLength(0);

    // Unchanged times of a completed visit are no change, and nothing is sent.
    await gateway.updateVisit!(2, { clientId: 2, startedAt: '2026-12-01T10:00:00+02:00', endedAt: '2026-12-01T09:00:00Z' });
    expect(fetchMock.mock.calls.filter((call) => call[1]?.method === 'PATCH')).toHaveLength(0);
  });

  it('cancels a visit and has no delete', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 1 }));
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpCalendarGateway(5);

    await gateway.cancelVisit!(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/visits/1/cancel');
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
    expect(fetchMock.mock.calls[0][1].body).toBeUndefined();
    expect(gateway.deleteVisit).toBeNull();
    expect(gateway.isPreview).toBe(false);
    await expect(gateway.cancelVisit!(0)).rejects.toBeInstanceOf(VisitGatewayError);
  });
});
