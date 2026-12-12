import { completedMinutes, plannedWeekStart, uniqueVisits, visitDay, visitIncomeCents } from '../features/calendar/calendarRules';
import type { ReportFigures, ReportGateway, ReportQuery } from '../features/reports/reportGateway';
import { addDays } from '../features/visits/visitTime';
import { decimalInCents } from '../features/visits/visitRules';
import type { VisitRecord } from '../types/visitRecord';
import { previewVisitCalendarGateway } from './visitFixtures';

/**
 * Where a visit falls in a period, as the backend reports decide it: by its day, or for a visit
 * planned only for a week, by that week. A week partly outside the period is counted apart.
 */
function placeInPeriod(visit: VisitRecord, query: ReportQuery): 'in' | 'partial-week' | 'out' {
  const day = visitDay(visit);
  if (day) {
    if (day >= query.from && day <= query.to) {
      return 'in';
    }
    return 'out';
  }
  const monday = plannedWeekStart(visit);
  if (!monday) {
    return 'out';
  }
  const sunday = addDays(monday, 6);
  if (monday >= query.from && sunday <= query.to) {
    return 'in';
  }
  if (sunday < query.from || monday > query.to) {
    return 'out';
  }
  return 'partial-week';
}

/**
 * The figures of the shared preview visits, in the shape the backend reports give. Like the
 * backend, it cannot give the cancelled visits of a service, nor the expenses of a client or a
 * service: they are left unknown, never zero.
 */
export function previewFigures(visits: VisitRecord[], query: ReportQuery): ReportFigures {
  const figures: ReportFigures = {
    completedVisitCount: 0,
    plannedVisitCount: 0,
    cancelledVisitCount: 0,
    partialWeekPlannedVisitCount: 0,
    completedMinutes: 0,
    completedVisitsWithoutDuration: 0,
    plannedMinutes: 0,
    plannedVisitsWithoutDuration: 0,
    distanceHundredths: 0,
    completedVisitsWithoutDistance: 0,
    distanceSources: null,
    serviceValueCents: 0,
    completedVisitsWithoutValue: 0,
    expenses: { kind: 'known', totalCents: 0 },
  };
  let cancelled = 0;
  let expensesCents = 0;
  let expensesKnown = true;
  for (const visit of uniqueVisits(visits)) {
    if (query.clientId !== null && visit.clientId !== query.clientId) {
      continue;
    }
    if (query.serviceId !== null && visit.serviceId !== query.serviceId) {
      continue;
    }
    const place = placeInPeriod(visit, query);
    if (place === 'out') {
      continue;
    }
    if (place === 'partial-week') {
      if (visit.status === 'planned') {
        figures.partialWeekPlannedVisitCount += 1;
      }
      continue;
    }
    if (visit.status === 'planned') {
      figures.plannedVisitCount += 1;
      if (visit.plannedDurationMinutes !== null && visit.plannedDurationMinutes > 0) {
        figures.plannedMinutes += visit.plannedDurationMinutes;
      } else {
        figures.plannedVisitsWithoutDuration += 1;
      }
      continue;
    }
    if (visit.status === 'cancelled') {
      cancelled += 1;
      continue;
    }
    figures.completedVisitCount += 1;
    const minutes = completedMinutes(visit);
    if (minutes === null) {
      figures.completedVisitsWithoutDuration += 1;
    } else {
      figures.completedMinutes += minutes;
    }
    let hundredths: number | null = null;
    if (visit.distanceKm !== null) {
      hundredths = decimalInCents(visit.distanceKm);
    }
    if (hundredths === null) {
      figures.completedVisitsWithoutDistance += 1;
    } else {
      figures.distanceHundredths += hundredths;
    }
    const value = visitIncomeCents(visit);
    if (value === null) {
      figures.completedVisitsWithoutValue += 1;
    } else {
      figures.serviceValueCents += value;
    }
    if (visit.expensesCents === null) {
      expensesKnown = false;
    } else {
      expensesCents += visit.expensesCents;
    }
  }
  figures.cancelledVisitCount = cancelled;
  if (query.serviceId !== null) {
    figures.cancelledVisitCount = null;
  }
  if (query.clientId !== null || query.serviceId !== null) {
    figures.expenses = { kind: 'not-by-filter' };
  } else if (!expensesKnown) {
    figures.expenses = { kind: 'unknown' };
  } else {
    figures.expenses = { kind: 'known', totalCents: expensesCents };
  }
  return figures;
}

/**
 * The preview reports: the same visit store as Käynnit, so both views count the same visits.
 * Nothing is sent anywhere, and no Excel export is offered.
 */
export const previewReportGateway: ReportGateway = {
  isPreview: true,
  combinedFilter: false,

  async loadOptions() {
    return previewVisitCalendarGateway.loadOptions();
  },

  async loadFigures(query: ReportQuery) {
    if (query.clientId !== null && query.serviceId !== null) {
      throw new Error('A report cannot be limited by a client and a service at the same time.');
    }
    const visits = await previewVisitCalendarGateway.loadVisits();
    return previewFigures(visits, query);
  },

  exportReport: null,
};
