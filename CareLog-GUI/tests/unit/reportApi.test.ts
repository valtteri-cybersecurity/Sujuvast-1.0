import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpReportGateway } from '../../src/api/reportApi';

const period = { from: '2026-11-01', to: '2026-11-30' };

const totals = {
  completed_visit_count: 6,
  completed_minutes: 360,
  completed_visits_without_duration: 1,
  planned_visit_count: 3,
  planned_minutes: 150,
  planned_visits_without_duration: 0,
  cancelled_visit_count: 2,
  partial_week_planned_visit_count: 1,
  partial_week_cancelled_visit_count: 0,
  completed_visits_without_distance: 2,
  completed_visits_without_value: 0,
  distance_km: '42.5',
  service_value: '192.00',
  expense_count: 2,
  total_amount: '18.40',
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP report gateway', () => {
  it('refuses an invalid organization', () => {
    for (const organizationId of [0, -1, 1.5, Number.NaN]) {
      expect(() => createHttpReportGateway(organizationId)).toThrow();
    }
  });

  it('reads the whole organization from the report summary of a custom period', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ period: {}, coverage_known: true, totals, metrics: {} }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpReportGateway(3).loadFigures({ ...period, clientId: null, serviceId: null }),
    ).resolves.toEqual({
      completedVisitCount: 6,
      plannedVisitCount: 3,
      cancelledVisitCount: 2,
      partialWeekPlannedVisitCount: 1,
      completedMinutes: 360,
      completedVisitsWithoutDuration: 1,
      plannedMinutes: 150,
      plannedVisitsWithoutDuration: 0,
      distanceHundredths: 4250,
      completedVisitsWithoutDistance: 2,
      distanceSources: null,
      serviceValueCents: 19200,
      completedVisitsWithoutValue: 0,
      expenses: { kind: 'known', totalCents: 1840 },
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/reports/summary?period=custom&start_date=2026-11-01&end_date=2026-11-30');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3' });
  });

  it('never shows a missing or malformed figure as zero', async () => {
    const broken: unknown[] = [
      { totals: { ...totals, distance_km: null } },
      { totals: { ...totals, service_value: 'abc' } },
      { totals: { ...totals, completed_minutes: -1 } },
      { totals: { ...totals, planned_visit_count: '3' } },
      { totals: null },
      [],
    ];
    for (const body of broken) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(
        createHttpReportGateway(1).loadFigures({ ...period, clientId: null, serviceId: null }),
      ).rejects.toMatchObject({ kind: 'unavailable' });
    }
  });

  it('maps refusals and treats a failed load as unavailable', async () => {
    const cases: [number, string][] = [
      [401, 'unauthorized'],
      [403, 'forbidden'],
      [422, 'invalid'],
      [500, 'unavailable'],
    ];
    for (const [status, kind] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status })));
      await expect(
        createHttpReportGateway(1).loadFigures({ ...period, clientId: null, serviceId: null }),
      ).rejects.toMatchObject({ kind });
    }
  });

  it('limits to one client with the client report, without expenses', async () => {
    const clientRow = {
      client_id: 4,
      name: 'Testi Asiakas',
      archived: false,
      planned_visit_count: 1,
      completed_visit_count: 2,
      cancelled_visit_count: 1,
      partial_week_planned_visit_count: 0,
      partial_week_cancelled_visit_count: 0,
      planned_minutes: 60,
      planned_visits_without_duration: 0,
      completed_minutes: 120,
      completed_visits_without_duration: 0,
      distance_km: '9.60',
      completed_visits_without_distance: 0,
      service_value: '64.00',
      completed_visits_without_value: 0,
    };
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ ...period, clients: [{ ...clientRow, client_id: 5 }, clientRow] }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const figures = await createHttpReportGateway(1).loadFigures({ ...period, clientId: 4, serviceId: null });

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/reports/clients?start_date=2026-11-01&end_date=2026-11-30');
    expect(figures).toMatchObject({
      completedVisitCount: 2,
      plannedVisitCount: 1,
      cancelledVisitCount: 1,
      completedMinutes: 120,
      distanceHundredths: 960,
      serviceValueCents: 6400,
      expenses: { kind: 'not-by-filter' },
    });
  });

  it('gives zero figures for a client without visits in the period', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ ...period, clients: [] })));

    const figures = await createHttpReportGateway(1).loadFigures({ ...period, clientId: 4, serviceId: null });

    expect(figures.completedVisitCount).toBe(0);
    expect(figures.cancelledVisitCount).toBe(0);
    expect(figures.expenses).toEqual({ kind: 'not-by-filter' });
  });

  it('limits to one service with the work-hours, mileage and revenue reports', async () => {
    const work = {
      services: [
        {
          service_id: 2,
          name: 'Esimerkkipalvelu',
          completed_visit_count: 3,
          completed_minutes: 180,
          completed_visits_without_duration: 0,
          planned_visit_count: 1,
          planned_minutes: 60,
          planned_visits_without_duration: 0,
          partial_week_planned_visit_count: 0,
        },
      ],
    };
    const mileage = {
      services: [
        { service_id: 2, name: 'Esimerkkipalvelu', completed_visit_count: 3, completed_visits_without_distance: 1, distance_km: '12.00' },
      ],
    };
    const revenue = {
      services: [
        { service_id: 2, name: 'Esimerkkipalvelu', completed_visit_count: 3, completed_visits_without_value: 0, service_value: '96.00' },
      ],
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(work))
      .mockResolvedValueOnce(jsonResponse(mileage))
      .mockResolvedValueOnce(jsonResponse(revenue));
    vi.stubGlobal('fetch', fetchMock);

    const figures = await createHttpReportGateway(1).loadFigures({ ...period, clientId: null, serviceId: 2 });

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/reports/work-hours?start_date=2026-11-01&end_date=2026-11-30',
      '/api/v1/reports/mileage?start_date=2026-11-01&end_date=2026-11-30',
      '/api/v1/reports/revenue?start_date=2026-11-01&end_date=2026-11-30',
    ]);
    expect(figures).toMatchObject({
      completedVisitCount: 3,
      plannedVisitCount: 1,
      cancelledVisitCount: null,
      completedMinutes: 180,
      distanceHundredths: 1200,
      completedVisitsWithoutDistance: 1,
      serviceValueCents: 9600,
      expenses: { kind: 'not-by-filter' },
    });
  });

  it('refuses a combined or invalid limit before any request', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpReportGateway(1);

    expect(gateway.combinedFilter).toBe(false);
    await expect(gateway.loadFigures({ ...period, clientId: 4, serviceId: 2 })).rejects.toMatchObject({
      kind: 'invalid',
    });
    await expect(gateway.loadFigures({ ...period, clientId: 0, serviceId: null })).rejects.toMatchObject({
      kind: 'invalid',
    });
    await expect(gateway.loadFigures({ ...period, clientId: null, serviceId: -2 })).rejects.toMatchObject({
      kind: 'invalid',
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('offers the clients and services by id and name only', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse([{ id: 4, first_name: 'Testi', last_name: 'Asiakas', phone: '000', email: null }]),
      )
      .mockResolvedValueOnce(jsonResponse([{ id: 2, name: 'Esimerkkipalvelu', description: null, default_hourly_rate: null }]));
    vi.stubGlobal('fetch', fetchMock);

    await expect(createHttpReportGateway(1).loadOptions()).resolves.toEqual({
      clients: [{ id: 4, name: 'Testi Asiakas', archived: false }],
      services: [{ id: 2, name: 'Esimerkkipalvelu', archived: false }],
    });
  });

  it('downloads the Excel export of the whole organization', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('xlsx-bytes', { status: 200, headers: { 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' } }));
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpReportGateway(3);
    if (gateway.exportReport === null) {
      throw new Error('The HTTP report gateway must offer an export.');
    }

    const file = await gateway.exportReport({ ...period, clientId: null, serviceId: null });

    expect(file.fileName).toBe('carelog-raportti.xlsx');
    expect(file.content.size).toBeGreaterThan(0);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/reports/export?period=custom&start_date=2026-11-01&end_date=2026-11-30');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '3' });
  });

  it('never exports a limited report or an empty file', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('', { status: 200, headers: { 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' } }));
    vi.stubGlobal('fetch', fetchMock);
    const gateway = createHttpReportGateway(1);
    if (gateway.exportReport === null) {
      throw new Error('The HTTP report gateway must offer an export.');
    }

    await expect(gateway.exportReport({ ...period, clientId: 4, serviceId: null })).rejects.toMatchObject({
      kind: 'invalid',
    });
    await expect(gateway.exportReport({ ...period, clientId: null, serviceId: 2 })).rejects.toMatchObject({
      kind: 'invalid',
    });
    expect(fetchMock).not.toHaveBeenCalled();
    await expect(gateway.exportReport({ ...period, clientId: null, serviceId: null })).rejects.toMatchObject({
      kind: 'unavailable',
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 403 })));
    await expect(gateway.exportReport({ ...period, clientId: null, serviceId: null })).rejects.toMatchObject({
      kind: 'forbidden',
    });
  });

  it('never saves a page of another type as the Excel file', async () => {
    const page = new Response('<html></html>', { status: 200, headers: { 'Content-Type': 'text/html' } });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(page));
    const gateway = createHttpReportGateway(1);
    if (gateway.exportReport === null) {
      throw new Error('The HTTP report gateway must offer an export.');
    }

    await expect(gateway.exportReport({ ...period, clientId: null, serviceId: null })).rejects.toMatchObject({
      kind: 'unavailable',
    });
  });

  it('treats a malformed row of the limited client as unavailable, not as zero', async () => {
    const row = { client_id: 4, completed_visit_count: 'kaksi', distance_km: '1.00' };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ ...period, clients: [row] })));

    await expect(
      createHttpReportGateway(1).loadFigures({ ...period, clientId: 4, serviceId: null }),
    ).rejects.toMatchObject({ kind: 'unavailable' });
  });

  it('gives no service figures when one of the three service reports fails', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ services: [] }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpReportGateway(1).loadFigures({ ...period, clientId: null, serviceId: 2 }),
    ).rejects.toMatchObject({ kind: 'unavailable' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
