import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpRouteGateway } from '../../src/api/routeApi';
import type { RouteRequest } from '../../src/features/routes/routeGateway';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function clientRoute(overrides: Partial<RouteRequest> = {}): RouteRequest {
  return {
    kind: 'client',
    clientId: 2,
    name: '',
    description: '',
    legs: [{ from: 'Koti', to: 'Kauppa', distanceKm: '4.20' }],
    ...overrides,
  };
}

async function kindOf(promise: Promise<unknown>): Promise<string> {
  const error = await promise.catch((caught: unknown) => caught);
  return (error as VisitGatewayError).kind;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP route gateway', () => {
  it('lists the saved trips of the active clients as one-leg client routes', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/v1/alias-clients') {
        return jsonResponse([
          { id: 2, nickname: 'Pihlaja', archived: false },
          { id: 3, nickname: 'Vanha', archived: true },
        ]);
      }
      return jsonResponse([{ id: 8, client_id: 2, start_location: 'Koti', destination: 'Kauppa', distance_km: '4.20' }]);
    });
    vi.stubGlobal('fetch', fetchMock);

    const data = await createHttpRouteGateway(5).load();

    expect(data.clients).toEqual([{ id: 2, name: 'Pihlaja' }]);
    expect(data.clientRoutes).toEqual([
      {
        id: 'client-8',
        kind: 'client',
        name: 'Koti – Kauppa',
        isDefault: false,
        clientId: 2,
        legs: [{ from: 'Koti', to: 'Kauppa', distanceKm: '4.20' }],
      },
    ]);
    expect(data.ownRoutes).toEqual([]);
    expect(data.places).toEqual([]);
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/alias-clients', '/api/v1/clients/2/trips']);
  });

  it('saves, changes and deletes a one-leg client route', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token');
    const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
      void url;
      void init;
      return jsonResponse({ id: 9 }, 201);
    });
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpRouteGateway(5);

    await expect(gateway.createRoute(clientRoute({ name: 'Koti – Kauppa' }))).resolves.toEqual({ id: 'client-9' });
    await gateway.updateRoute('client-9', clientRoute());
    await gateway.deleteRoute('client-9');

    const calls = fetchMock.mock.calls.map((call) => [call[0], call[1].method]);
    expect(calls).toEqual([
      ['/api/v1/clients/2/trips', 'POST'],
      ['/api/v1/trips/9', 'PATCH'],
      ['/api/v1/trips/9', 'DELETE'],
    ]);
    expect(JSON.parse(String(fetchMock.mock.calls[0][1].body))).toEqual({
      start_location: 'Koti',
      destination: 'Kauppa',
      distance_km: '4.20',
    });
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'X-Organization-Id': '5', 'X-CSRF-Token': 'token' });
  });

  it('refuses what the backend cannot keep before sending anything', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpRouteGateway(5);
    const twoLegs = [
      { from: 'Koti', to: 'Kauppa', distanceKm: null },
      { from: 'Kauppa', to: 'Koti', distanceKm: null },
    ];

    expect(await kindOf(gateway.createRoute(clientRoute({ legs: twoLegs })))).toBe('invalid');
    expect(await kindOf(gateway.createRoute(clientRoute({ kind: 'own', clientId: null })))).toBe('invalid');
    expect(await kindOf(gateway.createRoute(clientRoute({ description: 'Torstaisin' })))).toBe('invalid');
    expect(await kindOf(gateway.createRoute(clientRoute({ name: 'Kauppareissu' })))).toBe('invalid');
    expect(await kindOf(gateway.createRoute(clientRoute({ clientId: null })))).toBe('invalid');
    expect(await kindOf(gateway.updateRoute('own-1', clientRoute()))).toBe('invalid');
    expect(await kindOf(gateway.deleteRoute('client-1e3'))).toBe('invalid');
    expect(await kindOf(gateway.deleteRoute('client-../1'))).toBe('invalid');
    const place = { alias: 'Kauppa', officialName: '', address: 'Katu 1', clientId: null, found: null };
    expect(await kindOf(gateway.createPlace(place))).toBe('unavailable');
    expect(await kindOf(gateway.updatePlace('p-1', place))).toBe('unavailable');
    expect(await kindOf(gateway.deletePlace('p-1'))).toBe('unavailable');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(gateway.distanceKm('Koti', 'Kauppa')).toBeNull();
    expect(gateway.errandSearch).toBeNull();
    expect(gateway.isPreview).toBe(false);
  });
});
