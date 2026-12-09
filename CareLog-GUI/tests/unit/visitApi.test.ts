import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpVisitGateway } from '../../src/api/visitApi';

const request = { client_id: 1, service_id: 2, planned_date: '2026-12-08', planned_at: '2026-12-08T07:00:00.000Z' };

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubCookie(value: string) {
  vi.spyOn(document, 'cookie', 'get').mockReturnValue(value);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP visit gateway', () => {
  it('refuses an invalid organization', () => {
    for (const organizationId of [0, -1, 1.5, Number.NaN]) {
      expect(() => createHttpVisitGateway(organizationId)).toThrow();
    }
  });

  it('posts the request with the organization and CSRF headers', async () => {
    stubCookie('other=1; __Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 7 }, 201));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(3).createPlannedVisit(request)).resolves.toEqual({ id: 7 });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/visits/planned');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3', 'X-CSRF-Token': 'token-value' });
    expect(JSON.parse(init.body)).toEqual(request);
  });

  it('fetches a CSRF cookie first when there is none', async () => {
    const cookie = vi.spyOn(document, 'cookie', 'get').mockReturnValue('');
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/auth/csrf') {
        cookie.mockReturnValue('__Host-carelog_csrf=fresh');
        return new Response(null, { status: 204 });
      }
      return jsonResponse({ id: 9 }, 201);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(1).createPlannedVisit(request)).resolves.toEqual({ id: 9 });

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/auth/csrf', '/api/v1/visits/planned']);
  });

  it('sends no visit when the CSRF cookie cannot be obtained', async () => {
    stubCookie('');
    for (const status of [204, 503]) {
      const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status }));
      vi.stubGlobal('fetch', fetchMock);

      await expect(createHttpVisitGateway(1).createPlannedVisit(request)).rejects.toMatchObject({
        kind: 'unavailable',
      });
      expect(fetchMock).toHaveBeenCalledTimes(1);
    }
  });

  it('maps definite refusals and treats server or network failures as unknown', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const cases: [number, string][] = [
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [404, 'not-found'],
      [422, 'invalid'],
      [429, 'rate-limited'],
      [500, 'unknown-outcome'],
      [503, 'unknown-outcome'],
    ];
    for (const [status, kind] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({}, status)));
      await expect(createHttpVisitGateway(1).createPlannedVisit(request)).rejects.toMatchObject({ kind });
    }

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    await expect(createHttpVisitGateway(1).createPlannedVisit(request)).rejects.toMatchObject({
      kind: 'unknown-outcome',
    });
  });

  it('does not report success for a response without a visit id', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({}, 200)));

    await expect(createHttpVisitGateway(1).createPlannedVisit(request)).rejects.toMatchObject({
      kind: 'unknown-outcome',
    });
  });

  it('keeps only the displayed client fields', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([{ id: 1, first_name: 'Ada', last_name: 'Testi', phone: '000' }]))
      .mockResolvedValueOnce(jsonResponse([{ id: 2, name: 'Palvelu', default_hourly_rate: '10.00' }]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(1).loadOptions()).resolves.toEqual({
      clients: [{ id: 1, name: 'Ada Testi' }],
      services: [{ id: 2, name: 'Palvelu', defaultHourlyRate: '10.00' }],
    });
  });
});

describe('HTTP visit gateway for planned visits, completion and trips', () => {
  const plannedRow = {
    id: 11,
    client_id: 1,
    service_id: 2,
    status: 'planned',
    priority: 1,
    planned_week: null,
    planned_date: '2026-12-07',
    planned_at: '2026-12-07T12:00:00Z',
    planned_duration_minutes: 60,
    description: 'Synteettinen kuvaus',
    price: '32.00',
  };
  const completion = { started_at: '2026-12-07T12:00:00.000Z', ended_at: '2026-12-07T13:00:00.000Z' };
  const trip = { legs: [{ start_location: 'Koti', destination: 'Kauppa', distance_km: '4.80' }] };

  it('loads the planned visits of the organization and keeps only the shown fields', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([plannedRow]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(4).loadPlannedVisits()).resolves.toEqual([
      {
        id: 11,
        clientId: 1,
        serviceId: 2,
        plannedWeek: null,
        plannedDate: '2026-12-07',
        plannedAt: '2026-12-07T12:00:00Z',
        plannedDurationMinutes: 60,
        price: '32.00',
      },
    ]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/visits/planned');
    expect(init.method).toBeUndefined();
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '4' });
  });

  it('treats a malformed list or a failed load as unavailable', async () => {
    for (const body of [{}, [{ ...plannedRow, id: 0 }], [{ ...plannedRow, client_id: '1' }], [null]]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(createHttpVisitGateway(1).loadPlannedVisits()).rejects.toMatchObject({ kind: 'unavailable' });
    }
    const cases: [number, string][] = [
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [500, 'unavailable'],
    ];
    for (const [status, kind] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({}, status)));
      await expect(createHttpVisitGateway(1).loadPlannedVisits()).rejects.toMatchObject({ kind });
    }
  });

  it('completes a visit with the organization and CSRF headers', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(3).completeVisit(11, { ...completion, note: 'Muistiinpano' })).resolves.toBeUndefined();

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/visits/11/complete');
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3', 'X-CSRF-Token': 'token-value' });
    expect(JSON.parse(init.body)).toEqual({ ...completion, note: 'Muistiinpano' });
  });

  it('saves the driven trip with PUT', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(3).saveVisitTrip(11, trip)).resolves.toBeUndefined();

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/visits/11/trip');
    expect(init.method).toBe('PUT');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3', 'X-CSRF-Token': 'token-value' });
    expect(JSON.parse(init.body)).toEqual(trip);
  });

  it('refuses an invalid visit id before any request is sent', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpVisitGateway(1);

    for (const visitId of [0, -1, 1.5, Number.NaN, 2147483648]) {
      await expect(gateway.completeVisit(visitId, completion)).rejects.toMatchObject({ kind: 'invalid' });
      await expect(gateway.saveVisitTrip(visitId, trip)).rejects.toMatchObject({ kind: 'invalid' });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends nothing when the CSRF cookie cannot be obtained', async () => {
    stubCookie('');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(1).completeVisit(11, completion)).rejects.toMatchObject({ kind: 'unavailable' });
    await expect(createHttpVisitGateway(1).saveVisitTrip(11, trip)).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/auth/csrf', '/api/v1/auth/csrf']);
  });

  it('maps refusals and treats server or network failures of a write as unknown', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const cases: [number, string][] = [
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [404, 'not-found'],
      [422, 'invalid'],
      [429, 'rate-limited'],
      [500, 'unknown-outcome'],
      [502, 'unknown-outcome'],
    ];
    for (const [status, kind] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({}, status)));
      await expect(createHttpVisitGateway(1).completeVisit(11, completion)).rejects.toMatchObject({ kind });
      await expect(createHttpVisitGateway(1).saveVisitTrip(11, trip)).rejects.toMatchObject({ kind });
    }

    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    await expect(createHttpVisitGateway(1).completeVisit(11, completion)).rejects.toMatchObject({ kind: 'unknown-outcome' });
    await expect(createHttpVisitGateway(1).saveVisitTrip(11, trip)).rejects.toMatchObject({ kind: 'unknown-outcome' });
  });
});

describe('HTTP visit gateway for routes and completed visits', () => {
  const completed = {
    client_id: 1,
    service_id: 2,
    started_at: '2026-12-07T08:00:00.000Z',
    ended_at: '2026-12-07T09:00:00.000Z',
    price: '32.00',
  };
  const tripRow = { id: 21, client_id: 1, start_location: 'Koti', destination: 'Asiakas', distance_km: '5.20' };

  it('posts a completed visit with only the accepted fields', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 31 }, 201));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(3).createCompletedVisit(completed)).resolves.toEqual({ id: 31 });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/visits/completed');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3', 'X-CSRF-Token': 'token-value' });
    expect(JSON.parse(init.body)).toEqual(completed);
    expect(JSON.parse(init.body)).not.toHaveProperty('distance_km');
  });

  it('treats a completed visit without an id as an unknown outcome', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({}, 201)));
    await expect(createHttpVisitGateway(1).createCompletedVisit(completed)).rejects.toMatchObject({ kind: 'unknown-outcome' });
  });

  it('loads the trips of a client as one-leg routes without a name or a default', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([tripRow]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpVisitGateway(4).loadClientRoutes(1)).resolves.toEqual([
      {
        id: 'client-21',
        kind: 'client',
        name: '',
        isDefault: false,
        legs: [{ from: 'Koti', to: 'Asiakas', distanceKm: '5.20' }],
      },
    ]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/clients/1/trips');
    expect(init.method).toBeUndefined();
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '4' });
  });

  it('refuses an invalid client id and treats malformed trips as unavailable', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    for (const clientId of [0, -1, 1.5, Number.NaN]) {
      await expect(createHttpVisitGateway(1).loadClientRoutes(clientId)).rejects.toMatchObject({ kind: 'invalid' });
    }
    expect(fetchMock).not.toHaveBeenCalled();

    for (const body of [{}, [{ ...tripRow, id: 0 }], [{ ...tripRow, destination: 5 }], [null]]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(createHttpVisitGateway(1).loadClientRoutes(1)).rejects.toMatchObject({ kind: 'unavailable' });
    }
  });

  it('offers no own routes, no route memory and no errand search yet', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpVisitGateway(1);
    const route = { kind: 'client' as const, routeId: 'client-21', name: '', legs: [] };

    expect(gateway.errandSearch).toBeNull();
    await expect(gateway.loadOwnRoutes()).resolves.toBeNull();
    await expect(gateway.rememberPlannedRoute(11, route)).resolves.toBe(false);
    await expect(gateway.loadPlannedRoute(11)).resolves.toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
