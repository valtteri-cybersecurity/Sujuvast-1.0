import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasRouteGateway } from '../../src/api/aliasRouteApi';
import type { RouteRequest, PlaceRequest } from '../../src/features/routes/routeGateway';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP Alias route gateway', () => {
  it('blocks unsupported operations without network requests', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    const gateway = createHttpAliasRouteGateway(7);

    const route: RouteRequest = {
      kind: 'client',
      clientId: 1,
      name: '',
      description: '',
      legs: [{
        from: 'Koti',
        to: 'Kauppa',
        distanceKm: '4.20',
      }],
    };

    const place: PlaceRequest = {
      alias: 'Kauppa',
      officialName: '',
      address: '',
      clientId: null,
      found: null,
    };

    await expect(gateway.load())
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.createRoute(route))
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.updateRoute('client-1', route))
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.deleteRoute('client-1'))
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.createPlace(place))
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.updatePlace('p-1', place))
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateway.deletePlace('p-1'))
      .rejects.toMatchObject({ kind: 'forbidden' });

    expect(gateway.isPreview).toBe(false);
    expect(gateway.errandSearch).toBeNull();
    expect(gateway.distanceKm('Koti', 'Kauppa')).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('rejects invalid organization identifiers', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    for (const id of [0, -1, 1.5, NaN, Infinity, 2147483648]) {
      expect(() => createHttpAliasRouteGateway(id)).toThrow();
    }

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
