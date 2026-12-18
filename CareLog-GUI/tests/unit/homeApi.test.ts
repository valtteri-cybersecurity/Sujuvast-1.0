import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpHomeGateway } from '../../src/api/homeApi';
import {
  buildHomeData,
  formatKilometres,
  formatLongDay,
  formatUpcomingTime,
  formatWorkTime,
} from '../../src/features/home/homeDisplay';

// Saturday 12 December 2026 at 10:00 in Finland.
const NOW = new Date('2026-12-12T08:00:00Z');

function totals(overrides: Record<string, unknown> = {}) {
  return {
    completed_visit_count: 2,
    completed_minutes: 405,
    completed_visits_without_duration: 0,
    planned_visit_count: 1,
    planned_minutes: 60,
    planned_visits_without_duration: 0,
    cancelled_visit_count: 0,
    partial_week_planned_visit_count: 0,
    partial_week_cancelled_visit_count: 0,
    completed_visits_without_distance: 1,
    completed_visits_without_value: 0,
    distance_km: '28.50',
    service_value: '180.00',
    expense_count: 1,
    total_amount: '31.50',
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubBackend(visits: unknown[]) {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.startsWith('/api/v1/reports/summary?period=day')) {
      return jsonResponse({ totals: totals() });
    }
    if (url.startsWith('/api/v1/reports/summary?period=week')) {
      return jsonResponse({ totals: totals({ completed_visit_count: 6, planned_visit_count: 6, service_value: '780.00', total_amount: '135.00' }) });
    }
    if (url.startsWith('/api/v1/visits?')) {
      return jsonResponse(visits);
    }
    if (url === '/api/v1/clients') {
      return jsonResponse([{ id: 4, first_name: 'Testi', last_name: 'Asiakas', phone: '000' }]);
    }
    if (url === '/api/v1/services') {
      return jsonResponse([{ id: 2, name: 'Kauppa-asiointi', description: null, default_hourly_rate: null }]);
    }
    return new Response(null, { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const plannedVisit = {
  id: 31,
  client_id: 4,
  service_id: 2,
  status: 'planned',
  planned_week: null,
  visit_date: '2026-12-12',
  planned_at: '2026-12-12T12:00:00Z',
  started_at: null,
  ended_at: null,
  price: null,
  distance_km: null,
  planned_duration_minutes: 60,
  duration_minutes: null,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('home display', () => {
  it('formats kilometres, work time and the long day', () => {
    expect(formatKilometres(2800)).toBe('28 km');
    expect(formatKilometres(2850)).toBe('28,5 km');
    expect(formatKilometres(2805)).toBe('28,05 km');
    expect(formatWorkTime(405)).toBe('6 h 45 min');
    expect(formatWorkTime(45)).toBe('45 min');
    expect(formatLongDay('2026-12-12')).toBe('Lauantai 12. joulukuuta');
    expect(formatLongDay('2027-01-21')).toBe('Torstai 21. tammikuuta');
  });

  it('names today, tomorrow, another day and a week-only visit', () => {
    const base = { id: 1, plannedWeek: null, serviceName: 'P', clientName: 'A' };
    expect(formatUpcomingTime({ ...base, day: '2026-12-12', time: '14:00' }, '2026-12-12')).toBe('Tänään klo 14:00');
    expect(formatUpcomingTime({ ...base, day: '2026-12-13', time: '' }, '2026-12-12')).toBe('Huomenna');
    expect(formatUpcomingTime({ ...base, day: '2026-12-16', time: '10:00' }, '2026-12-12')).toBe('Ke 16.12. klo 10:00');
    expect(formatUpcomingTime({ ...base, day: null, plannedWeek: '2026-12-14', time: '' }, '2026-12-12')).toBe(
      'vko 51',
    );
  });

  it('shows an unknown financial result as not available, never as the service value', () => {
    const figures = {
      completedVisitCount: 0,
      plannedVisitCount: 0,
      tripCount: 0,
      distanceHundredths: 0,
      completedMinutes: 0,
      serviceValueCents: 1000,
      expensesCents: null,
    };
    const data = buildHomeData(figures, figures, [], '2026-12-12');
    const result = data.summaryCards[0].metrics.find((metric) => metric.id === 'financial-result');
    expect(result?.value).toBe('Ei saatavilla');
    expect(data.upcomingVisits).toEqual([]);
  });
});

describe('HTTP home gateway', () => {
  it('refuses an invalid organization', () => {
    for (const organizationId of [0, -1, 1.5, Number.NaN]) {
      expect(() => createHttpHomeGateway(organizationId)).toThrow();
    }
  });

  it('reads today, this week and the next planned visits of the organization', async () => {
    const fetchMock = stubBackend([plannedVisit]);

    const data = await createHttpHomeGateway(3, () => NOW).load();

    const urls = fetchMock.mock.calls.map((call) => call[0]);
    expect(urls).toEqual([
      '/api/v1/reports/summary?period=day&anchor=2026-12-12',
      '/api/v1/reports/summary?period=week&anchor=2026-12-12',
      '/api/v1/visits?status=planned&start_date=2026-12-12&end_date=2027-01-11&sort=oldest&limit=3',
      '/api/v1/clients',
      '/api/v1/services',
    ]);
    for (const call of fetchMock.mock.calls) {
      expect((call as unknown[])[1]).toMatchObject({ headers: { 'X-Organization-Id': '3' } });
    }

    expect(data.summaryCards[0]).toMatchObject({ title: 'Tänään', subtitle: 'Lauantai 12. joulukuuta' });
    const today = data.summaryCards[0].metrics;
    expect(today.map((metric) => metric.value)).toEqual(['3', '1', '28,5 km', '148,50 €']);
    const week = data.summaryCards[1].metrics;
    expect(week.map((metric) => metric.value)).toEqual(['12', '5', '28,5 km', '645,00 €']);
    expect(data.upcomingVisits).toEqual([
      { id: 'visit-31', time: 'Tänään klo 14:00', description: 'Kauppa-asiointi', customerName: 'Testi Asiakas' },
    ]);
    const weekly = data.weeklyMetrics.map((metric) => metric.value);
    expect(weekly).toEqual(['12', '6', '6', '28,5 km', '780,00 €', '6 h 45 min', '645,00 €']);
  });

  it('names an archived client or service as unknown instead of failing', async () => {
    stubBackend([{ ...plannedVisit, client_id: 99, service_id: 98 }]);

    const data = await createHttpHomeGateway(1, () => NOW).load();

    expect(data.upcomingVisits[0]).toMatchObject({
      description: 'Tuntematon palvelu',
      customerName: 'Tuntematon asiakas',
    });
  });

  it('treats a malformed visit or a failed load as unavailable', async () => {
    const broken: unknown[] = [
      { ...plannedVisit, id: 0 },
      { ...plannedVisit, visit_date: '12.12.2026' },
      { ...plannedVisit, planned_at: 'huomenna' },
      null,
    ];
    for (const visit of broken) {
      stubBackend([visit]);
      await expect(createHttpHomeGateway(1, () => NOW).load()).rejects.toMatchObject({ kind: 'unavailable' });
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 503 })));
    await expect(createHttpHomeGateway(1, () => NOW).load()).rejects.toMatchObject({ kind: 'unavailable' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    await expect(createHttpHomeGateway(1, () => NOW).load()).rejects.toMatchObject({ kind: 'unauthorized' });
  });
});
