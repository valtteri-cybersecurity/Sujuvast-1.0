import { afterEach, describe, expect, it, vi } from 'vitest';
import { createSessionGateways } from '../../src/app/session/sessionGateways';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Sujuvast Alias session gateways', () => {
  it('uses only Alias client endpoints within the organization', async () => {
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      expect(new Headers(init?.headers).get('X-Organization-Id')).toBe('7');

      const url = String(input);

      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return Response.json([
          { id: 1, nickname: 'Pihlaja', archived: false },
          { id: 2, nickname: 'Vanha', archived: true },
        ]);
      }

      if (url === '/api/v1/services') {
        return Response.json([]);
      }

      throw new Error(`Unexpected URL: ${url}`);
    });

    vi.stubGlobal('fetch', fetchMock);

    const gateways = createSessionGateways(7);

    expect(gateways.organizationId).toBe(7);

    const visits = await gateways.visit.loadOptions();
    expect(visits.clients).toEqual([
      { id: 1, name: 'Pihlaja' },
    ]);

    const reports = await gateways.reports.loadOptions();
    expect(reports.clients).toEqual([
      { id: 1, name: 'Pihlaja', archived: false },
    ]);

    const calendar = await gateways.calendar.loadOptions();
    expect(calendar.clients).toEqual([
      { id: 1, name: 'Pihlaja', archived: false },
      { id: 2, name: 'Vanha', archived: true },
    ]);

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/alias-clients?after_id=0&limit=50',
      '/api/v1/services',
      '/api/v1/alias-clients?after_id=0&limit=50',
      '/api/v1/alias-clients?after_id=0&limit=50',
      '/api/v1/services',
    ]);
  });

  it('blocks unsupported Alias operations without Business fallback', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    const gateways = createSessionGateways(7);

    await expect(gateways.visit.loadPlannedVisits())
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateways.routes.load())
      .rejects.toMatchObject({ kind: 'forbidden' });

    await expect(gateways.reports.loadFigures({
      from: '2026-12-01',
      to: '2026-12-31',
      clientId: null,
      serviceId: null,
    })).rejects.toMatchObject({ kind: 'unavailable' });

    expect(gateways.reports.exportReport).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
