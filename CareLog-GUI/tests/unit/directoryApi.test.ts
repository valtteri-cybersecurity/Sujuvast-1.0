import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpClientGateway } from '../../src/api/clientApi';
import { createHttpServiceGateway } from '../../src/api/serviceApi';

// Synthetic rows only; no real person is named.
const clientRow = {
  id: 4,
  first_name: 'Testi',
  last_name: 'Asiakas',
  phone: '000 000 0000',
  email: null,
  street_address: 'Esimerkkikatu 1',
  postal_code: '00100',
  city: 'Esimerkkilä',
};

const serviceRow = { id: 2, name: 'Esimerkkipalvelu', description: null, default_hourly_rate: '32.00' };

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubCookie(value: string) {
  vi.spyOn(document, 'cookie', 'get').mockReturnValue(value);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HTTP client gateway', () => {
  it('refuses an invalid organization', () => {
    for (const organizationId of [0, -1, 1.5, Number.NaN]) {
      expect(() => createHttpClientGateway(organizationId)).toThrow();
    }
  });

  it('loads the clients of the organization as active clients without linked services', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([clientRow]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpClientGateway(3).loadClients()).resolves.toEqual([
      {
        id: 4,
        firstName: 'Testi',
        lastName: 'Asiakas',
        phone: '000 000 0000',
        email: null,
        streetAddress: 'Esimerkkikatu 1',
        postalCode: '00100',
        city: 'Esimerkkilä',
        archived: false,
        serviceIds: [],
      },
    ]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/clients');
    expect(init.method).toBeUndefined();
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3' });
  });

  it('treats a malformed list or a failed load as unavailable, never as an empty list', async () => {
    const bodies: unknown[] = [
      { clients: [] },
      [null],
      [{ ...clientRow, id: 0 }],
      [{ ...clientRow, first_name: null }],
      [{ ...clientRow, phone: 5 }],
    ];
    for (const body of bodies) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(createHttpClientGateway(1).loadClients()).rejects.toMatchObject({ kind: 'unavailable' });
    }
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    await expect(createHttpClientGateway(1).loadClients()).rejects.toMatchObject({ kind: 'unavailable' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    await expect(createHttpClientGateway(1).loadClients()).rejects.toMatchObject({ kind: 'unauthorized' });
  });

  it('creates a client with the organization and CSRF headers', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 12 }, 201));
    vi.stubGlobal('fetch', fetchMock);
    const request = {
      first_name: 'Testi',
      last_name: 'Asiakas',
      phone: null,
      email: null,
      street_address: null,
      postal_code: null,
      city: null,
    };

    await expect(createHttpClientGateway(3).createClient(request)).resolves.toEqual({ id: 12 });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/clients');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3', 'X-CSRF-Token': 'token-value' });
    expect(JSON.parse(init.body)).toEqual(request);
  });

  it('does not report a created client without an id as saved', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    for (const body of [{}, { id: '12' }, { id: 0 }, null, []]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body, 201)));
      await expect(
        createHttpClientGateway(1).createClient({
          first_name: 'Testi',
          last_name: 'Asiakas',
          phone: null,
          email: null,
          street_address: null,
          postal_code: null,
          city: null,
        }),
      ).rejects.toMatchObject({ kind: 'unknown-outcome' });
    }
  });

  it('updates with PATCH and archives with POST', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpClientGateway(2);

    await gateway.updateClient(4, { phone: null });
    await gateway.archiveClient(4);

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/clients/4');
    expect(fetchMock.mock.calls[0][1].method).toBe('PATCH');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ phone: null });
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/clients/4/archive');
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
    expect(fetchMock.mock.calls[1][1].headers).toMatchObject({ 'X-CSRF-Token': 'token-value' });
  });

  it('treats a server or network failure of a write as an unknown outcome', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 500 })));
    await expect(createHttpClientGateway(1).archiveClient(4)).rejects.toMatchObject({ kind: 'unknown-outcome' });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    await expect(createHttpClientGateway(1).updateClient(4, { city: null })).rejects.toMatchObject({
      kind: 'unknown-outcome',
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 422 })));
    await expect(createHttpClientGateway(1).updateClient(4, { city: null })).rejects.toMatchObject({
      kind: 'invalid',
    });
  });

  it('refuses an invalid client id and sends nothing for unsupported actions', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpClientGateway(1);

    for (const clientId of [0, -1, 1.5, 2147483648]) {
      await expect(gateway.updateClient(clientId, {})).rejects.toMatchObject({ kind: 'invalid' });
      await expect(gateway.archiveClient(clientId)).rejects.toMatchObject({ kind: 'invalid' });
      await expect(gateway.loadClientRoutes(clientId)).rejects.toMatchObject({ kind: 'invalid' });
    }
    await expect(gateway.restoreClient(4)).rejects.toMatchObject({ kind: 'unavailable' });
    expect(gateway.linkServices).toBeNull();
    expect(gateway.isPreview).toBe(false);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('sends no client when the CSRF cookie cannot be obtained', async () => {
    stubCookie('');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpClientGateway(1).archiveClient(4)).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/auth/csrf']);
  });

  it('loads the saved trips of a client as one-leg routes', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(jsonResponse([{ id: 5, start_location: 'Koti', destination: 'Kauppa', distance_km: '4.80' }]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpClientGateway(1).loadClientRoutes(4)).resolves.toEqual([
      {
        id: 'client-5',
        kind: 'client',
        name: '',
        isDefault: false,
        legs: [{ from: 'Koti', to: 'Kauppa', distanceKm: '4.80' }],
      },
    ]);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/clients/4/trips');
  });
});

describe('HTTP service gateway', () => {
  it('refuses an invalid organization', () => {
    for (const organizationId of [0, -1, 1.5, Number.NaN]) {
      expect(() => createHttpServiceGateway(organizationId)).toThrow();
    }
  });

  it('loads the services of the organization as active services', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([serviceRow]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpServiceGateway(3).loadServices()).resolves.toEqual([
      { id: 2, name: 'Esimerkkipalvelu', description: null, defaultHourlyRate: '32.00', archived: false },
    ]);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/services');
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'X-Organization-Id': '3' });
  });

  it('treats a malformed list or a failed load as unavailable', async () => {
    for (const body of [{}, [null], [{ ...serviceRow, id: '2' }], [{ ...serviceRow, default_hourly_rate: 32 }]]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(createHttpServiceGateway(1).loadServices()).rejects.toMatchObject({ kind: 'unavailable' });
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 503 })));
    await expect(createHttpServiceGateway(1).loadServices()).rejects.toMatchObject({ kind: 'unavailable' });
  });

  it('creates and updates a service with the CSRF header', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ id: 8 }, 201))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpServiceGateway(1);
    const request = { name: 'Esimerkkipalvelu', description: null, default_hourly_rate: '30.00' };

    await expect(gateway.createService(request)).resolves.toEqual({ id: 8 });
    await gateway.updateService(8, { default_hourly_rate: null });

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/services');
    expect(fetchMock.mock.calls[0][1].method).toBe('POST');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(request);
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/services/8');
    expect(fetchMock.mock.calls[1][1].method).toBe('PATCH');
    expect(fetchMock.mock.calls[1][1].headers).toMatchObject({ 'X-CSRF-Token': 'token-value' });
  });

  it('does not report a service without an id as saved', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    for (const body of [{}, [], { id: 0 }]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body, 201)));
      await expect(
        createHttpServiceGateway(1).createService({ name: 'Esimerkki', description: null, default_hourly_rate: null }),
      ).rejects.toMatchObject({ kind: 'unknown-outcome' });
    }
  });

  it('sends no service when the CSRF cookie cannot be obtained', async () => {
    stubCookie('');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 503 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpServiceGateway(1).createService({ name: 'Esimerkki', description: null, default_hourly_rate: null }),
    ).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('sends nothing for an invalid id or for archiving, which the backend does not support', async () => {
    stubCookie('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpServiceGateway(1);

    await expect(gateway.updateService(0, {})).rejects.toMatchObject({ kind: 'invalid' });
    await expect(gateway.archiveService(2)).rejects.toMatchObject({ kind: 'unavailable' });
    await expect(gateway.restoreService(2)).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
