import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasReportGateway } from '../../src/api/reportApi';

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HTTP Alias report gateway', () => {
  it('uses active nicknames and identifiers with the organization header', async () => {
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input);
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return jsonResponse([
          { id: 8, nickname: 'Kutsumanimi', archived: false },
          { id: 9, nickname: 'Arkistoitu', archived: true },
        ]);
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpAliasReportGateway(12).loadOptions()).resolves.toEqual({
      clients: [{ id: 8, name: 'Kutsumanimi', archived: false }], services: [],
    });
    expect(fetchMock.mock.calls[0][1]?.headers).toMatchObject({ 'X-Organization-Id': '12' });
  });

  it('paginates more than 50 Alias clients', async () => {
    const firstPage: { id: number; nickname: string; archived: boolean }[] = [];
    for (let id = 1; id <= 50; id += 1) {
      firstPage.push({ id, nickname: `Asiakas ${id}`, archived: false });
    }
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input);
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') return jsonResponse(firstPage);
      if (url === '/api/v1/alias-clients?after_id=50&limit=50') {
        return jsonResponse([{ id: 51, nickname: 'Viimeinen', archived: false }]);
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const options = await createHttpAliasReportGateway(2).loadOptions();
    expect(options.clients).toHaveLength(51);
    expect(options.clients[50]).toEqual({ id: 51, name: 'Viimeinen', archived: false });
  });

  it('rejects malformed Alias responses without Business fallback', async () => {
    const fetchMock = vi.fn<typeof fetch>(async (input) => {
      const url = String(input);
      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return jsonResponse([{ id: '1', nickname: 'Virheellinen', archived: false }]);
      }
      throw new Error(`Unexpected URL: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpAliasReportGateway(3).loadOptions()).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/alias-clients?after_id=0&limit=50']);
  });

  it('blocks unsupported reports and Excel export without requests', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpAliasReportGateway(4);
    const query = { from: '2026-12-01', to: '2026-12-31', clientId: null, serviceId: null };

    await expect(gateway.loadFigures(query)).rejects.toMatchObject({ kind: 'unavailable' });
    expect(gateway.exportReport).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
