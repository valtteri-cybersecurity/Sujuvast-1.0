import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasHomeGateway, createHttpHomeGateway } from '../../src/api/homeApi';

const NOW = new Date('2026-12-12T08:00:00Z');

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function totals() {
  return {
    completed_visit_count: 0,
    completed_minutes: 0,
    completed_visits_without_duration: 0,
    planned_visit_count: 0,
    planned_minutes: 0,
    planned_visits_without_duration: 0,
    cancelled_visit_count: 0,
    partial_week_planned_visit_count: 0,
    partial_week_cancelled_visit_count: 0,
    completed_visits_without_distance: 0,
    completed_visits_without_value: 0,
    distance_km: '0',
    service_value: '0',
    expense_count: 0,
    total_amount: '0',
  };
}

const visit = {
  id: 8,
  client_id: 51,
  service_id: 2,
  status: 'planned',
  planned_week: null,
  visit_date: '2026-12-12',
  planned_at: null,
};

function backend(clients: unknown[], visits: unknown[] = [visit]) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith('/api/v1/reports/summary?')) {
      return response({ totals: totals() });
    }
    if (url.startsWith('/api/v1/visits?')) {
      return response(visits);
    }
    if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
      return response(clients);
    }
    if (url === '/api/v1/alias-clients?after_id=50&limit=50') {
      return response([{ id: 51, nickname: 'Nimimerkki', archived: false }]);
    }
    if (url === '/api/v1/alias-clients?after_id=51&limit=50') {
      return response([]);
    }
    if (url === '/api/v1/services') {
      return response([{ id: 2, name: 'Palvelu' }]);
    }
    if (url === '/api/v1/clients') {
      return response([{ id: 51, first_name: 'Business', last_name: 'Asiakas' }]);
    }
    return response({}, 404);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP Alias home gateway', () => {
  it('uses nicknames, pages beyond 50 clients and keeps the selected organization', async () => {
    const clients = [];
    for (let id = 1; id <= 50; id += 1) {
      clients.push({ id, nickname: `Asiakas ${id}`, archived: false });
    }
    const fetchMock = backend(clients);

    const data = await createHttpAliasHomeGateway(7, () => NOW).load();

    expect(data.upcomingVisits[0].customerName).toBe('Nimimerkki');
    expect(fetchMock.mock.calls.map((call) => call[0])).toContain('/api/v1/alias-clients?after_id=50&limit=50');
    for (const call of fetchMock.mock.calls) {
      expect((call as unknown[])[1]).toMatchObject({ headers: { 'X-Organization-Id': '7' } });
    }
    expect(fetchMock.mock.calls.map((call) => call[0])).not.toContain('/api/v1/clients');
  });

  it('treats archived clients as unknown', async () => {
    const fetchMock = backend([{ id: 51, nickname: 'Arkistoitu', archived: true }]);

    const data = await createHttpAliasHomeGateway(7, () => NOW).load();

    expect(data.upcomingVisits[0].customerName).toBe('Tuntematon asiakas');
    expect(fetchMock.mock.calls.map((call) => call[0])).not.toContain('/api/v1/clients');
  });

  it('never calls Business clients when Alias loading fails', async () => {
    const fetchMock = backend([{ id: 51, nickname: 'Arkistoitu', archived: true }]);
    fetchMock.mockImplementation(async (url: string) => {
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return response({}, 503);
      }
      if (url.startsWith('/api/v1/reports/summary?')) {
        return response({ totals: totals() });
      }
      if (url.startsWith('/api/v1/visits?')) {
        return response([visit]);
      }
      return response({}, 404);
    });

    await expect(createHttpAliasHomeGateway(7, () => NOW).load()).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).not.toContain('/api/v1/clients');
  });

  it('keeps the Business gateway on the Business client endpoint', async () => {
    const fetchMock = backend([]);
    await createHttpHomeGateway(7, () => NOW).load();
    expect(fetchMock.mock.calls.map((call) => call[0])).toContain('/api/v1/clients');
    expect(fetchMock.mock.calls.map((call) => call[0]).some((url) => url.startsWith('/api/v1/alias-clients'))).toBe(false);
  });
});
