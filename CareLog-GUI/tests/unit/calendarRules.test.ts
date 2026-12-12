import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { ACTIVE_INDUSTRY, visitsSectionLabel, visitsSectionLabels } from '../../src/config/terminology';
import {
  formatWeekRange,
  formatWeekTitle,
  isoWeekOf,
  isoWeeksInYear,
  mondayOfIsoWeek,
  monthGridWeeks,
  weekDays,
  weekStartOf,
} from '../../src/features/calendar/calendarDates';
import {
  calculateTotals,
  canComplete,
  createEmptyCriteria,
  dateRangeOf,
  groupVisits,
  matchesDateRange,
  searchVisits,
  uniqueVisits,
  visitDay,
  visitsInPeriod,
  visitsOnDay,
  weekOnlyVisits,
  yearMonthTotals,
} from '../../src/features/calendar/calendarRules';
import type { SearchCriteria } from '../../src/features/calendar/calendarRules';
import { calendarReturnPath, readCalendarState, writeCalendarState } from '../../src/features/calendar/calendarState';
import { draftFromVisit, plannedChanges, readFormRequest } from '../../src/features/visits/calendarPrefill';
import { formatFinnishCurrency } from '../../src/features/home/financialResult';
import {
  previewClientGateway,
  previewVisitCalendarGateway,
  previewVisitGateway,
} from '../../src/mocks/visitFixtures';
import { authenticatedPrimaryItems, bottomNavigationItems } from '../../src/navigation/navigationConfig';
import type { CalendarOptions, VisitRecord } from '../../src/types/visitRecord';

// 12:30 on Tuesday 8 December 2026 in Helsinki. The relative preview visits are placed from it.
const NOW = new Date('2026-12-08T10:30:00Z');
const TODAY = '2026-12-08';
const PENA = 5;
const HILMA = 6;
const AINO = 7;
const KAUPPA = 5;
const PANKKI = 6;
const SIIVOUS = 7;

beforeAll(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterAll(() => {
  vi.useRealTimers();
});

function visit(changes: Partial<VisitRecord>): VisitRecord {
  return {
    id: 1,
    clientId: 1,
    serviceId: 1,
    status: 'planned',
    plannedWeek: null,
    plannedDate: null,
    plannedAt: null,
    plannedDurationMinutes: null,
    startedAt: null,
    endedAt: null,
    price: null,
    distanceKm: null,
    expensesCents: 0,
    priority: 2,
    description: null,
    note: null,
    ...changes,
  };
}

function criteria(changes: Partial<SearchCriteria>): SearchCriteria {
  return { ...createEmptyCriteria(), ...changes };
}

function ids(visits: { id: number }[]): number[] {
  const found: number[] = [];
  for (const item of visits) {
    found.push(item.id);
  }
  found.sort((first, second) => first - second);
  return found;
}

describe('calendar dates', () => {
  it('counts ISO weeks across the year boundary 2026/2027, where 2026 has a week 53', () => {
    expect(isoWeeksInYear(2026)).toBe(53);
    expect(isoWeeksInYear(2025)).toBe(52);
    expect(isoWeekOf('2026-12-28')).toEqual({ year: 2026, week: 53 });
    expect(isoWeekOf('2027-01-03')).toEqual({ year: 2026, week: 53 });
    expect(isoWeekOf('2027-01-04')).toEqual({ year: 2027, week: 1 });
    expect(isoWeekOf('2025-12-29')).toEqual({ year: 2026, week: 1 });
    expect(mondayOfIsoWeek(2026, 53)).toBe('2026-12-28');
    expect(mondayOfIsoWeek(2027, 1)).toBe('2027-01-04');
    expect(mondayOfIsoWeek(2025, 53)).toBeNull();
    expect(formatWeekRange('2026-12-28')).toBe('28.12.2026–3.1.2027');
    expect(formatWeekRange('2026-11-30')).toBe('30.11.–6.12.2026');
    expect(formatWeekTitle('2025-02-03')).toBe('vko 6 (3.–9.2.2025)');
  });

  it('starts and ends a month grid on whole weeks', () => {
    const december = monthGridWeeks('2026-12');
    expect(december).toHaveLength(5);
    expect(december[0][0]).toBe('2026-11-30');
    expect(december[4][6]).toBe('2027-01-03');
    const february = monthGridWeeks('2027-02');
    expect(february).toHaveLength(4);
    expect(february[0][0]).toBe('2027-02-01');
    expect(february[3][6]).toBe('2027-02-28');
  });

  it('keeps seven separate days in the weeks of the clock changes', () => {
    expect(weekDays('2026-03-23')).toEqual([
      '2026-03-23',
      '2026-03-24',
      '2026-03-25',
      '2026-03-26',
      '2026-03-27',
      '2026-03-28',
      '2026-03-29',
    ]);
    expect(weekDays('2026-10-19')[6]).toBe('2026-10-25');
    expect(weekStartOf('2026-10-25')).toBe('2026-10-19');
    // 02:30 in Helsinki on the night the clocks move forward, and 03:30 when they move back.
    expect(visitDay(visit({ status: 'completed', startedAt: '2026-03-29T00:30:00Z' }))).toBe('2026-03-29');
    expect(visitDay(visit({ status: 'completed', startedAt: '2026-10-25T00:30:00Z' }))).toBe('2026-10-25');
  });
});

describe('visit days and ranges', () => {
  it('puts a completed visit on its Helsinki completion day and a planned one on its planned day', () => {
    const late = visit({ status: 'completed', startedAt: '2026-06-30T21:30:00Z', plannedDate: '2026-06-28' });
    expect(visitDay(late)).toBe('2026-07-01');
    const planned = visit({ plannedDate: '2026-06-28', plannedAt: '2026-06-28T07:00:00Z' });
    expect(visitDay(planned)).toBe('2026-06-28');
    // A past planned visit stays planned and is not completed by itself.
    expect(planned.status).toBe('planned');
    expect(canComplete(planned, TODAY)).toBe(true);
    expect(canComplete(visit({ plannedDate: '2026-12-09' }), TODAY)).toBe(false);
  });

  it('includes both ends of a range and matches a week-only visit by any day of its week', () => {
    const onEnd = visit({ plannedDate: '2026-06-30' });
    expect(matchesDateRange(onEnd, { from: '2026-06-01', to: '2026-06-30' })).toBe(true);
    expect(matchesDateRange(onEnd, { from: '2026-06-30', to: '2026-06-30' })).toBe(true);
    expect(matchesDateRange(onEnd, { from: '2026-07-01', to: null })).toBe(false);
    const weekOnly = visit({ plannedWeek: '2026-12-28' });
    expect(visitDay(weekOnly)).toBeNull();
    expect(matchesDateRange(weekOnly, { from: '2027-01-03', to: '2027-01-10' })).toBe(true);
    expect(matchesDateRange(weekOnly, { from: '2027-01-04', to: null })).toBe(false);
    expect(matchesDateRange(weekOnly, { from: null, to: '2026-12-27' })).toBe(false);
    expect(weekOnlyVisits([weekOnly], '2026-12-28')).toHaveLength(1);
    // Never on an invented day.
    expect(visitsOnDay([weekOnly], '2026-12-28')).toHaveLength(0);
    // A visit without a day or a week matches only when no date limits the search.
    expect(matchesDateRange(visit({}), { from: null, to: null })).toBe(true);
    expect(matchesDateRange(visit({}), { from: '2026-01-01', to: null })).toBe(false);
  });

  it('counts a visit once when weeks are combined', () => {
    const one = visit({ id: 7, plannedDate: '2026-12-31' });
    expect(uniqueVisits([one, { ...one }, one])).toHaveLength(1);
    expect(visitsInPeriod([one, one], '2026-12-01', '2027-01-31')).toHaveLength(1);
    expect(calculateTotals([one, one]).visitCount).toBe(1);
  });

  it('splits the days of Menneet and Tulevat at today, with no day in both', () => {
    expect(dateRangeOf(criteria({ datePreset: 'past' }), TODAY)).toEqual({ from: null, to: '2026-12-07' });
    expect(dateRangeOf(criteria({ datePreset: 'upcoming' }), TODAY)).toEqual({ from: TODAY, to: null });
    expect(dateRangeOf(criteria({ datePreset: 'this-week' }), TODAY)).toEqual({ from: '2026-12-07', to: '2026-12-13' });
    expect(dateRangeOf(criteria({ datePreset: 'this-month' }), TODAY)).toEqual({ from: '2026-12-01', to: '2026-12-31' });
    expect(dateRangeOf(criteria({ datePreset: 'month-year', year: 2026, month: null }), TODAY)).toEqual({
      from: '2026-01-01',
      to: '2026-12-31',
    });
    expect(dateRangeOf(criteria({ datePreset: 'all' }), TODAY)).toBeNull();
  });
});

describe('totals', () => {
  const completed = visit({
    id: 1,
    status: 'completed',
    startedAt: '2026-06-02T07:00:00Z',
    endedAt: '2026-06-02T08:30:00Z',
    price: '30.00',
    distanceKm: '12.40',
    expensesCents: 500,
  });

  it('counts only completed visits as completed, planned ones as an estimate and never a cancelled one', () => {
    const planned = visit({ id: 2, plannedDurationMinutes: 60, price: '30.00' });
    const cancelled = visit({ id: 3, status: 'cancelled', plannedDurationMinutes: 120, price: '30.00' });
    const totals = calculateTotals([completed, planned, cancelled]);
    expect(totals.visitCount).toBe(3);
    expect(totals.completedCount).toBe(1);
    expect(totals.plannedCount).toBe(1);
    expect(totals.cancelledCount).toBe(1);
    expect(totals.completedMinutes).toBe(90);
    expect(totals.plannedMinutes).toBe(60);
    expect(totals.completedDistance).toBe(1240);
    expect(totals.incomeCents).toBe(4500);
    expect(totals.expensesCents).toBe(500);
    // Tulos is income minus expenses, not the rate times the time.
    expect(totals.resultCents).toBe(4000);
  });

  it('leaves Tulos unknown when a price is missing or the expenses are not known', () => {
    const noPrice = visit({ ...completed, id: 4, price: null });
    const totals = calculateTotals([completed, noPrice]);
    expect(totals.incomeCents).toBeNull();
    expect(totals.resultCents).toBeNull();
    expect(formatFinnishCurrency(totals.resultCents)).toBe('Ei saatavilla');
    const unknownExpenses = visit({ ...completed, id: 5, expensesCents: null });
    const second = calculateTotals([completed, unknownExpenses]);
    expect(second.incomeCents).toBe(9000);
    expect(second.resultCents).toBeNull();
  });

  it('groups by the id, so two clients with the same name stay apart', () => {
    const options: CalendarOptions = {
      clients: [
        { id: 1, name: 'Sama Nimi', archived: false },
        { id: 2, name: 'Sama Nimi', archived: true },
      ],
      services: [{ id: 1, name: 'Palvelu', archived: false }],
    };
    const groups = groupVisits(
      [visit({ id: 1, clientId: 1 }), visit({ id: 2, clientId: 2 }), visit({ id: 3, clientId: 1 })],
      'client',
      options,
    );
    expect(groups).toHaveLength(2);
    expect(groups[0].id).toBe(1);
    expect(groups[0].visits).toHaveLength(2);
    expect(groups[1].id).toBe(2);
    expect(groups[1].archived).toBe(true);
    expect(groupVisits([visit({ id: 1, clientId: 1 }), visit({ id: 2, clientId: 2 })], 'service', options)).toHaveLength(1);
  });
});

describe('the seven search use cases on the preview data', () => {
  let visits: VisitRecord[] = [];
  let options: CalendarOptions;

  beforeAll(async () => {
    visits = await previewVisitCalendarGateway.loadVisits();
    options = await previewVisitCalendarGateway.loadOptions();
  });

  it('1: every past visit of Pena, over all time', () => {
    const found = searchVisits(visits, criteria({ clientId: PENA, datePreset: 'past' }), TODAY);
    expect(ids(found)).toEqual([203, 204, 207, 208, 211, 213, 216, 219, 220, 221, 301, 302]);
    const totals = calculateTotals(found);
    expect(totals.completedCount).toBe(11);
    expect(totals.cancelledCount).toBe(1);
  });

  it('2: every future visit of Pena', () => {
    const found = searchVisits(visits, criteria({ clientId: PENA, datePreset: 'upcoming' }), TODAY);
    expect(ids(found)).toEqual([222, 231, 305, 311, 314]);
    expect(calculateTotals(found).plannedCount).toBe(5);
  });

  it('3: Pena in a range, both ends included, by the Helsinki day', () => {
    const june = criteria({ clientId: PENA, datePreset: 'range', from: '2026-06-01', to: '2026-06-30' });
    expect(ids(searchVisits(visits, june, TODAY))).toEqual([208, 211, 213, 216]);
    const toJuly = criteria({ clientId: PENA, datePreset: 'range', from: '2026-06-17', to: '2026-07-01' });
    expect(ids(searchVisits(visits, toJuly, TODAY))).toEqual([208, 216, 219]);
  });

  it('4: Pena with the service Kaupassa käynti', () => {
    const found = searchVisits(visits, criteria({ clientId: PENA, serviceId: KAUPPA }), TODAY);
    expect(ids(found)).toEqual([220, 221, 222, 231, 301, 302, 305, 314]);
  });

  it('5: Pankkiasiointi of every client in June 2026: six completed, three clients', () => {
    const all = searchVisits(visits, criteria({ serviceId: PANKKI, datePreset: 'month-year', year: 2026, month: 6 }), TODAY);
    expect(all).toHaveLength(8);
    const completed = searchVisits(
      visits,
      criteria({ serviceId: PANKKI, datePreset: 'month-year', year: 2026, month: 6, status: 'completed' }),
      TODAY,
    );
    expect(completed).toHaveLength(6);
    const totals = calculateTotals(completed);
    expect(totals.clientCount).toBe(3);
    expect(totals.completedMinutes).toBe(270);
    expect(totals.completedDistance).toBe(2520);
    expect(totals.incomeCents).toBe(16200);
    expect(totals.resultCents).toBe(16200);
    const groups = groupVisits(completed, 'client', options);
    const counts: Record<string, number> = {};
    for (const group of groups) {
      counts[group.name] = group.visits.length;
    }
    expect(counts).toEqual({ 'Aino Esimerkki': 1, 'Hilma Esimerkki': 2, 'Pena Esimerkki': 3 });
    expect(groups[2].id).toBe(PENA);
  });

  it('6: completed Siivous visits of a chosen year', () => {
    const year2026 = searchVisits(
      visits,
      criteria({ serviceId: SIIVOUS, datePreset: 'month-year', year: 2026, month: null, status: 'completed' }),
      TODAY,
    );
    expect(ids(year2026)).toEqual([204, 205, 206, 208, 209, 210]);
    const totals = calculateTotals(year2026);
    expect(totals.completedMinutes).toBe(720);
    expect(totals.incomeCents).toBe(36000);
    expect(totals.resultCents).toBe(35650);
    const year2025 = searchVisits(
      visits,
      criteria({ serviceId: SIIVOUS, datePreset: 'month-year', year: 2025, month: null, status: 'completed' }),
      TODAY,
    );
    expect(ids(year2025)).toEqual([201, 202, 203]);
    // One visit of 2025 has unknown expenses, so its Tulos is not shown.
    expect(calculateTotals(year2025).resultCents).toBeNull();
  });

  it('7: every visit of a client regardless of service or time, archived clients included', () => {
    expect(searchVisits(visits, criteria({ clientId: PENA }), TODAY)).toHaveLength(17);
    expect(ids(searchVisits(visits, criteria({ clientId: 4 }), TODAY))).toEqual([223, 224]);
    const archived = options.clients.find((client) => client.id === 4);
    expect(archived?.archived).toBe(true);
    const archivedService = options.services.find((service) => service.id === 4);
    expect(archivedService?.archived).toBe(true);
    expect(ids(searchVisits(visits, criteria({ serviceId: 4 }), TODAY))).toEqual([225, 226]);
  });

  it('combines the criteria with AND', () => {
    expect(ids(searchVisits(visits, criteria({ clientId: HILMA, status: 'planned' }), TODAY))).toEqual([
      218, 232, 308, 312, 316,
    ]);
    expect(
      searchVisits(visits, criteria({ clientId: AINO, serviceId: PANKKI, datePreset: 'month-year', year: 2026, month: 6 }), TODAY),
    ).toHaveLength(2);
    expect(searchVisits(visits, criteria({ clientId: AINO, datePreset: 'today' }), TODAY)).toHaveLength(1);
  });

  it('sums each month of a year, the empty months with zero figures', () => {
    const months = yearMonthTotals(visits, 2026);
    expect(months).toHaveLength(12);
    expect(months[0].month).toBe('2026-01');
    expect(months[11].month).toBe('2026-12');
    // Nothing is planned or done in February 2027.
    expect(yearMonthTotals(visits, 2027)[1].totals).toMatchObject({
      visitCount: 0,
      completedCount: 0,
      completedMinutes: 0,
      completedDistance: 0,
      resultCents: 0,
    });
    // June 2026: six completed Pankkiasiointi visits and one Siivous visit; the cancelled and the
    // planned visit are not completed.
    expect(months[5].totals).toMatchObject({ visitCount: 9, completedCount: 7, plannedCount: 1, cancelledCount: 1 });
    expect(months[5].totals.resultCents).toBe(22200);
    // December 2026 with the busy day: 4 completed, 17 planned, 1 cancelled.
    expect(months[11].totals).toMatchObject({ completedCount: 4, plannedCount: 17, cancelledCount: 1 });
    // A visit started 00:30 on 1 July in Helsinki is a July visit.
    expect(ids(visitsInPeriod(visits, '2026-07-01', '2026-07-31'))).toContain(219);
    expect(ids(visitsInPeriod(visits, '2026-06-01', '2026-06-30'))).not.toContain(219);
  });

  it('puts 31.12.2026 in December 2026 although its ISO week 53 ends in 2027', () => {
    const december = ids(visitsInPeriod(visits, '2026-12-01', '2026-12-31'));
    expect(december).toContain(230);
    expect(december).toContain(231);
    expect(december).not.toContain(232);
    const january = ids(visitsInPeriod(visits, '2027-01-01', '2027-01-31'));
    expect(january).toContain(232);
    expect(january).not.toContain(231);
    const year2026 = yearMonthTotals(visits, 2026);
    const year2027 = yearMonthTotals(visits, 2027);
    expect(year2026[11].totals.plannedCount).toBeGreaterThan(0);
    // The week-only visit of week 53 is a planned visit of both months, as in their month views,
    // but of the year 2026 only once.
    expect(ids(visitsInPeriod(visits, '2026-01-01', '2026-12-31')).filter((id) => id === 233)).toHaveLength(1);
    expect(ids(visitsInPeriod(visits, '2027-01-01', '2027-01-31'))).toContain(233);
    expect(year2027[0].totals.completedCount).toBe(0);
    // A month with an unknown expense or price leaves its Tulos unknown, never invented.
    const year2025 = yearMonthTotals(visits, 2025);
    let unknownMonths = 0;
    for (const entry of year2025) {
      if (entry.totals.completedCount > 0 && entry.totals.resultCents === null) {
        unknownMonths += 1;
      }
    }
    expect(unknownMonths).toBe(1);
  });

  it('shows the busy day in full and the week-only visit of week 53 apart', () => {
    expect(visitsOnDay(visits, '2026-12-10')).toHaveLength(7);
    expect(ids(weekOnlyVisits(visits, '2026-12-28'))).toEqual([233]);
    expect(ids(weekOnlyVisits(visits, '2026-12-07'))).toEqual([103]);
    // Week 53 is part of both December and January; within one period each visit counts once.
    expect(ids(visitsInPeriod(visits, '2026-12-28', '2027-01-03'))).toEqual([230, 231, 232, 233]);
  });
});

describe('address state', () => {
  it('writes only ids and choices and reads them back', () => {
    const params = new URLSearchParams('nakyma=kuukausi&pvm=2026-06-15&aika=kuukausi&vuosi=2026&kk=6&palvelu=6&tila=toteutunut&auki=5,6');
    const state = readCalendarState(params, TODAY);
    expect(state.view).toBe('month');
    expect(state.criteria).toEqual(
      criteria({ datePreset: 'month-year', year: 2026, month: 6, serviceId: 6, status: 'completed' }),
    );
    expect(state.openGroups).toEqual([5, 6]);
    expect(writeCalendarState(state, TODAY).toString()).toBe(params.toString());
  });

  it('reads and writes the year view', () => {
    const state = readCalendarState(new URLSearchParams('nakyma=vuosi&pvm=2025-01-01'), TODAY);
    expect(state.view).toBe('year');
    expect(state.anchor).toBe('2025-01-01');
    expect(writeCalendarState(state, TODAY).toString()).toBe('nakyma=vuosi&pvm=2025-01-01');
    expect(readCalendarState(new URLSearchParams('nakyma=muu'), TODAY).view).toBe('week');
  });

  it('ignores values that do not parse and keeps the return inside the calendar', () => {
    const state = readCalendarState(new URLSearchParams('pvm=2026-02-30&asiakas=abc&tila=muu&aika=x'), TODAY);
    expect(state.anchor).toBe(TODAY);
    expect(state.criteria).toEqual(createEmptyCriteria());
    expect(calendarReturnPath('nakyma=kuukausi')).toBe('/kaynnit?nakyma=kuukausi');
    expect(calendarReturnPath('https://example.com/')).toMatch(/^\/kaynnit\?/);
    expect(calendarReturnPath(null)).toBe('/kaynnit');
  });

  it('reads the visit form request and fills a plan from a visit', () => {
    const request = readFormRequest(new URLSearchParams('tila=laaja&muokkaa=305&palaa=pvm%3D2026-12-09'));
    expect(request).toEqual({ mode: 'detailed', editId: 305, copyId: null, completeId: null, date: null, returnTo: 'pvm=2026-12-09' });
    const planned = visit({
      id: 9,
      clientId: 5,
      serviceId: 5,
      plannedDate: '2026-12-09',
      plannedAt: '2026-12-09T08:00:00Z',
      plannedDurationMinutes: 60,
      price: '34.00',
    });
    expect(draftFromVisit(planned, true)).toMatchObject({
      clientId: '5',
      serviceId: '5',
      price: '34,00',
      dateChoice: 'other',
      otherDate: '2026-12-09',
      startTime: '10:00',
      endTime: '11:00',
    });
    expect(draftFromVisit(planned, false).otherDate).toBe('');
    expect(
      plannedChanges({ client_id: 5, service_id: 5, planned_date: '2026-12-31', planned_at: '2026-12-31T08:00:00Z' }),
    ).toMatchObject({ plannedWeek: '2026-12-28', plannedDurationMinutes: null, note: null });
  });
});

describe('terminology', () => {
  it('names the visits section by the industry in one place', () => {
    expect(ACTIVE_INDUSTRY).toBe('kotiapu');
    expect(visitsSectionLabel()).toBe('Käynnit');
    expect(visitsSectionLabel('general')).toBe('Kalenteri');
    expect(visitsSectionLabels.kotiapu).toBe('Käynnit');
    const sidebarItem = authenticatedPrimaryItems.find((item) => item.id === 'week');
    const bottomItem = bottomNavigationItems.find((item) => item.id === 'week');
    expect(sidebarItem).toMatchObject({ label: 'Käynnit', implemented: true, path: '/kaynnit' });
    expect(bottomItem).toMatchObject({ label: 'Käynnit', implemented: true, path: '/kaynnit' });
  });
});

// These change the shared preview store, so they run after the counts above.
describe('one shared preview store', () => {
  it('lists only the due planned visits for completion', async () => {
    expect(ids(await previewVisitGateway.loadPlannedVisits())).toEqual([101, 102, 103, 218]);
  });

  it('shows a visit created, completed, cancelled or deleted in one view in the others at once', async () => {
    const created = await previewVisitGateway.createPlannedVisit({
      client_id: 6,
      service_id: 6,
      planned_date: TODAY,
      planned_at: '2026-12-08T13:00:00Z',
      planned_duration_minutes: 45,
      price: '36.00',
    });
    let calendar = await previewVisitCalendarGateway.loadVisits();
    expect(calendar.find((item) => item.id === created.id)).toMatchObject({ status: 'planned', plannedDate: TODAY });
    expect(ids(await previewVisitGateway.loadPlannedVisits())).toContain(created.id);

    await previewVisitCalendarGateway.cancelVisit(created.id);
    expect(ids(await previewVisitGateway.loadPlannedVisits())).not.toContain(created.id);

    await previewVisitGateway.completeVisit(101, {
      started_at: '2026-12-07T12:00:00Z',
      ended_at: '2026-12-07T13:00:00Z',
    });
    await previewVisitGateway.saveVisitTrip(101, {
      legs: [
        { start_location: 'Koti', destination: 'Asiakas', distance_km: '5.20' },
        { start_location: 'Asiakas', destination: 'Koti', distance_km: '5.40' },
      ],
    });
    calendar = await previewVisitCalendarGateway.loadVisits();
    expect(calendar.find((item) => item.id === 101)).toMatchObject({ status: 'completed', distanceKm: '10.60' });
    expect(ids(await previewVisitGateway.loadPlannedVisits())).not.toContain(101);

    await previewVisitCalendarGateway.deleteVisit?.(created.id);
    calendar = await previewVisitCalendarGateway.loadVisits();
    expect(calendar.find((item) => item.id === created.id)).toBeUndefined();
  });

  it('takes the names from the shared client records', async () => {
    await previewClientGateway.updateClient(3, { first_name: 'Uusinimi' });
    const options = await previewVisitCalendarGateway.loadOptions();
    expect(options.clients.find((client) => client.id === 3)?.name).toBe('Uusinimi 3');
    await previewClientGateway.updateClient(3, { first_name: 'Esimerkkiasiakas' });
  });
});
