import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { calculateTotals, visitsInPeriod } from '../../src/features/calendar/calendarRules';
import { valueMinusExpenses } from '../../src/features/reports/reportFormat';
import type { ReportFigures, ReportQuery } from '../../src/features/reports/reportGateway';
import { monthsOfYear } from '../../src/features/reports/reportPeriods';
import { previewFigures, previewReportGateway } from '../../src/mocks/reportPreview';
import { previewVisitCalendarGateway } from '../../src/mocks/visitFixtures';
import type { VisitRecord } from '../../src/types/visitRecord';

const NOW = new Date('2026-12-08T10:30:00Z');

function visit(changes: Partial<VisitRecord>): VisitRecord {
  return {
    id: 1,
    clientId: 1,
    serviceId: 1,
    status: 'completed',
    plannedWeek: null,
    plannedDate: '2026-06-10',
    plannedAt: '2026-06-10T07:00:00Z',
    plannedDurationMinutes: 60,
    startedAt: '2026-06-10T07:00:00Z',
    endedAt: '2026-06-10T08:00:00Z',
    price: '30.00',
    distanceKm: '5.50',
    expensesCents: 0,
    priority: 2,
    description: null,
    note: null,
    ...changes,
  };
}

function query(from: string, to: string, clientId: number | null = null, serviceId: number | null = null): ReportQuery {
  return { from, to, clientId, serviceId };
}

const JUNE = query('2026-06-01', '2026-06-30');

describe('preview report figures', () => {
  it('counts completed work only, and counts missing data apart instead of as zero', () => {
    const visits = [
      visit({ id: 1 }),
      visit({ id: 1 }),
      visit({ id: 2, price: null, distanceKm: null, expensesCents: 250 }),
      visit({ id: 3, endedAt: null }),
      visit({ id: 4, status: 'planned', startedAt: null, endedAt: null, plannedDurationMinutes: 45 }),
      visit({ id: 5, status: 'planned', startedAt: null, endedAt: null, plannedDurationMinutes: null }),
      visit({ id: 6, status: 'cancelled', startedAt: null, endedAt: null }),
      visit({ id: 7, plannedDate: '2026-07-01', startedAt: '2026-07-01T07:00:00Z', endedAt: '2026-07-01T08:00:00Z' }),
    ];
    const figures = previewFigures(visits, JUNE);
    expect(figures).toEqual<ReportFigures>({
      completedVisitCount: 3,
      plannedVisitCount: 2,
      cancelledVisitCount: 1,
      partialWeekPlannedVisitCount: 0,
      completedMinutes: 120,
      completedVisitsWithoutDuration: 1,
      plannedMinutes: 45,
      plannedVisitsWithoutDuration: 1,
      distanceHundredths: 1100,
      completedVisitsWithoutDistance: 1,
      distanceSources: null,
      serviceValueCents: 3000,
      completedVisitsWithoutValue: 2,
      expenses: { kind: 'known', totalCents: 250 },
    });
    expect(valueMinusExpenses(figures)).toBeNull();
  });

  it('counts a visit planned only for a week by that week, apart when the week crosses the period', () => {
    const weekOnly = visit({
      id: 8,
      status: 'planned',
      plannedDate: null,
      plannedAt: null,
      startedAt: null,
      endedAt: null,
      plannedWeek: '2026-06-29',
    });
    expect(previewFigures([weekOnly], JUNE).partialWeekPlannedVisitCount).toBe(1);
    expect(previewFigures([weekOnly], JUNE).plannedVisitCount).toBe(0);
    expect(previewFigures([weekOnly], query('2026-06-29', '2026-07-05')).plannedVisitCount).toBe(1);
    expect(previewFigures([weekOnly], query('2026-07-06', '2026-07-31')).partialWeekPlannedVisitCount).toBe(0);
  });

  it('leaves the expenses of a client or a service and the cancelled visits of a service unknown', () => {
    const visits = [visit({ id: 1, expensesCents: 500 }), visit({ id: 2, status: 'cancelled', startedAt: null, endedAt: null })];
    const byClient = previewFigures(visits, query(JUNE.from, JUNE.to, 1));
    expect(byClient.expenses).toEqual({ kind: 'not-by-filter' });
    expect(byClient.cancelledVisitCount).toBe(1);
    const byService = previewFigures(visits, query(JUNE.from, JUNE.to, null, 1));
    expect(byService.expenses).toEqual({ kind: 'not-by-filter' });
    expect(byService.cancelledVisitCount).toBeNull();
    expect(previewFigures([visit({ id: 3, expensesCents: null })], JUNE).expenses).toEqual({ kind: 'unknown' });
  });

  it('refuses a client and a service together, as the backend cannot report them', async () => {
    await expect(previewReportGateway.loadFigures(query(JUNE.from, JUNE.to, 1, 1))).rejects.toThrow();
    expect(previewReportGateway.combinedFilter).toBe(false);
    expect(previewReportGateway.exportReport).toBeNull();
  });
});

describe('preview report figures of the shared visits', () => {
  let visits: VisitRecord[] = [];

  beforeAll(async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
    visits = await previewVisitCalendarGateway.loadVisits();
  });

  afterAll(() => {
    vi.useRealTimers();
  });

  const completedFields: (keyof ReportFigures)[] = [
    'completedVisitCount',
    'completedMinutes',
    'completedVisitsWithoutDuration',
    'distanceHundredths',
    'completedVisitsWithoutDistance',
    'serviceValueCents',
    'completedVisitsWithoutValue',
    'cancelledVisitCount',
  ];

  it('gives a year the sum of its months, so no visit is counted twice or lost', () => {
    for (const year of ['2025', '2026']) {
      const whole = previewFigures(visits, query(`${year}-01-01`, `${year}-12-31`));
      for (const field of completedFields) {
        let sum = 0;
        for (const month of monthsOfYear(year)) {
          sum += previewFigures(visits, query(month.from, month.to))[field] as number;
        }
        expect(sum, `${year} ${field}`).toBe(whole[field]);
      }
    }
  });

  it('gives the total the sum of its clients and of its services', async () => {
    const options = await previewVisitCalendarGateway.loadOptions();
    const year = query('2026-01-01', '2026-12-31');
    const whole = previewFigures(visits, year);
    for (const field of ['completedVisitCount', 'completedMinutes', 'distanceHundredths', 'serviceValueCents'] as const) {
      let byClients = 0;
      for (const client of options.clients) {
        byClients += previewFigures(visits, query(year.from, year.to, client.id))[field];
      }
      let byServices = 0;
      for (const service of options.services) {
        byServices += previewFigures(visits, query(year.from, year.to, null, service.id))[field];
      }
      expect(byClients, field).toBe(whole[field]);
      expect(byServices, field).toBe(whole[field]);
    }
  });

  it('agrees with the month summaries of Käynnit on visits, work, income, expenses and the result', () => {
    for (const month of [...monthsOfYear('2025'), ...monthsOfYear('2026')]) {
      const figures = previewFigures(visits, query(month.from, month.to));
      const totals = calculateTotals(visitsInPeriod(visits, month.from, month.to));
      expect(figures.completedVisitCount, month.from).toBe(totals.completedCount);
      expect(figures.completedMinutes, month.from).toBe(totals.completedMinutes);
      expect(figures.distanceHundredths, month.from).toBe(totals.completedDistance);
      expect(figures.cancelledVisitCount, month.from).toBe(totals.cancelledCount);
      expect(valueMinusExpenses(figures), month.from).toBe(totals.resultCents);
      // Käynnit lists a week-only visit of a week that crosses the month; the report counts it apart.
      expect(figures.plannedVisitCount + figures.partialWeekPlannedVisitCount, month.from).toBe(totals.plannedCount);
      if (totals.incomeCents === null) {
        expect(figures.completedVisitsWithoutValue, month.from).toBeGreaterThan(0);
      } else {
        expect(figures.completedVisitsWithoutValue, month.from).toBe(0);
        expect(figures.serviceValueCents, month.from).toBe(totals.incomeCents);
      }
      if (totals.expensesCents === null) {
        expect(figures.expenses, month.from).toEqual({ kind: 'unknown' });
      } else {
        expect(figures.expenses, month.from).toEqual({ kind: 'known', totalCents: totals.expensesCents });
      }
    }
  });

  it('places the visit of 1 July in Helsinki and the week 53 visits by their own days', () => {
    // June has six completed Pankkiasiointi visits and visit 208; visit 219 belongs to July.
    expect(previewFigures(visits, query('2026-06-01', '2026-06-30')).completedVisitCount).toBe(7);
    const july = previewFigures(visits, query('2026-07-01', '2026-07-31'));
    expect(july.completedVisitCount).toBe(1);
    const december = previewFigures(visits, query('2026-12-01', '2026-12-31'));
    const january = previewFigures(visits, query('2027-01-01', '2027-01-31'));
    const week53 = previewFigures(visits, query('2026-12-28', '2027-01-03'));
    // Visit 233 is planned only for week 53: whole in the week, apart in both months.
    expect(week53.plannedVisitCount).toBe(4);
    expect(december.partialWeekPlannedVisitCount).toBe(1);
    expect(january.partialWeekPlannedVisitCount).toBe(1);
  });
});
