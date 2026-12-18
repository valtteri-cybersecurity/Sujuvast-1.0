import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasVisitGateway } from '../../src/api/visitApi';

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubCookie(value = '__Host-carelog_csrf=token-value') {
  vi.spyOn(document, 'cookie', 'get').mockReturnValue(value);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HTTP Alias visit gateway', () => {
  it('uses paginated Alias client nicknames and keeps their identifiers', async () => {
    const firstPage = [];
    for (let id = 1; id <= 50; id += 1) {
      firstPage.push({ id, nickname: `Asiakas ${id}`, archived: false });
    }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(firstPage))
      .mockResolvedValueOnce(jsonResponse([{ id: 51, nickname: 'Viimeinen', archived: false }]))
      .mockResolvedValueOnce(jsonResponse([{ id: 7, name: 'Palvelu', default_hourly_rate: '10.00' }]));
    vi.stubGlobal('fetch', fetchMock);

    const options = await createHttpAliasVisitGateway(12).loadOptions();

    expect(options.clients).toHaveLength(51);
    expect(options.clients[0]).toEqual({ id: 1, name: 'Asiakas 1' });
    expect(options.clients[50]).toEqual({ id: 51, name: 'Viimeinen' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/alias-clients?after_id=0&limit=50',
      '/api/v1/alias-clients?after_id=50&limit=50',
      '/api/v1/services',
    ]);
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'X-Organization-Id': '12' });
  });

  it('filters archived Alias clients', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse([
        { id: 1, nickname: 'Aktiivinen', archived: false },
        { id: 2, nickname: 'Arkistoitu', archived: true },
      ]))
      .mockResolvedValueOnce(jsonResponse([]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpAliasVisitGateway(3).loadOptions()).resolves.toMatchObject({
      clients: [{ id: 1, name: 'Aktiivinen' }],
      services: [],
    });
    expect(fetchMock.mock.calls[0][0]).toContain('/v1/alias-clients?');
  });

  it('rejects invalid client identifiers and malformed Alias responses', async () => {
    const gateway = createHttpAliasVisitGateway(3);
    await expect(gateway.loadClientRoutes(0)).rejects.toMatchObject({ kind: 'invalid' });

    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([{ id: '1', nickname: 'Virheellinen', archived: false }]));
    vi.stubGlobal('fetch', fetchMock);
    await expect(gateway.loadOptions()).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/alias-clients?after_id=0&limit=50',
    ]);
  });

  it('does not call Business client or trip endpoints when Alias loading fails', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ detail: 'Unavailable' }, 503));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpAliasVisitGateway(4).loadOptions()).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/alias-clients?after_id=0&limit=50']);
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('/v1/clients'))).toBe(false);
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('/trips'))).toBe(false);
  });

  it('blocks unsupported visit, completion and route actions without requests', async () => {
    stubCookie();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpAliasVisitGateway(4);

    const actions = [
      gateway.createPlannedVisit({ client_id: 1, service_id: 1, planned_date: '2026-12-16', planned_at: '2026-12-16T08:00:00Z' }),
      gateway.loadPlannedVisits(),
      gateway.completeVisit(1, { started_at: '2026-12-16T08:00:00Z', ended_at: '2026-12-16T09:00:00Z' }),
      gateway.createCompletedVisit({ client_id: 1, service_id: 1, started_at: '2026-12-16T08:00:00Z', ended_at: '2026-12-16T09:00:00Z' }),
      gateway.saveVisitTrip(1, { legs: [] }),
      gateway.loadClientRoutes(1),
      gateway.loadOwnRoutes(),
      gateway.rememberPlannedRoute(1, { kind: 'client', routeId: 'client-1', legs: [], name: '' }),
      gateway.loadPlannedRoute(1),
    ];
    for (const action of actions) {
      await expect(action).rejects.toMatchObject({ kind: 'forbidden' });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
