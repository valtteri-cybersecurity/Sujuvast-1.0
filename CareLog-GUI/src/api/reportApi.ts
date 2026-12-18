// HTTP implementation of the report gateway. It is connected once authentication
// provides a session and the selected organization.
import type { ReportFigures, ReportGateway, ReportOptions, ReportQuery } from '../features/reports/reportGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { decimalInCents } from '../features/visits/visitRules';
import type { CalendarName } from '../types/visitRecord';
import { asRow, asRows, createOrganizationRequests, isValidId } from './organizationRequests';
import type { OrganizationRequests } from './organizationRequests';
import { createHttpAliasClientGateway } from './aliasClientApi';

// The name the backend gives the exported file in its Content-Disposition header.
const EXPORT_FILE_NAME = 'carelog-raportti.xlsx';
const EXPORT_MEDIA_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/** A count or minutes of a response: a whole number that is not negative. */
function wholeNumber(row: Record<string, unknown>, field: string): number {
  const value = row[field];
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

/** A decimal of a response in hundredths. A figure that cannot be read is never shown as zero. */
function hundredths(row: Record<string, unknown>, field: string): number {
  const value = row[field];
  if (typeof value !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  const result = decimalInCents(value);
  if (result === null) {
    throw new VisitGatewayError('unavailable');
  }
  return result;
}

/** The figures of a client or a service that had no visits in the period. */
function emptyFigures(cancelledVisitCount: number | null): ReportFigures {
  return {
    completedVisitCount: 0,
    plannedVisitCount: 0,
    cancelledVisitCount,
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
    expenses: { kind: 'not-by-filter' },
  };
}

/** Finds the row of one id in a list of a response, or null when the id has no row. */
function findRow(value: unknown, idField: string, id: number): Record<string, unknown> | null {
  for (const row of asRows(value)) {
    if (row[idField] === id) {
      return row;
    }
  }
  return null;
}

function periodParameters(query: ReportQuery): string {
  const parameters = new URLSearchParams();
  parameters.set('start_date', query.from);
  parameters.set('end_date', query.to);
  return parameters.toString();
}

/**
 * The whole organization from the reporting engine: GET /v1/reports/summary with the given
 * period parameters, for example period=day&anchor=2026-12-12. Shared with the home page.
 */
export async function loadSummary(requests: OrganizationRequests, parameters: string): Promise<ReportFigures> {
  const summary = asRow(await requests.read<unknown>(`/v1/reports/summary?${parameters}`));
  const totals = asRow(summary.totals);
  return {
    completedVisitCount: wholeNumber(totals, 'completed_visit_count'),
    plannedVisitCount: wholeNumber(totals, 'planned_visit_count'),
    cancelledVisitCount: wholeNumber(totals, 'cancelled_visit_count'),
    partialWeekPlannedVisitCount: wholeNumber(totals, 'partial_week_planned_visit_count'),
    completedMinutes: wholeNumber(totals, 'completed_minutes'),
    completedVisitsWithoutDuration: wholeNumber(totals, 'completed_visits_without_duration'),
    plannedMinutes: wholeNumber(totals, 'planned_minutes'),
    plannedVisitsWithoutDuration: wholeNumber(totals, 'planned_visits_without_duration'),
    distanceHundredths: hundredths(totals, 'distance_km'),
    completedVisitsWithoutDistance: wholeNumber(totals, 'completed_visits_without_distance'),
    // The backend does not record how each distance was measured yet.
    distanceSources: null,
    serviceValueCents: hundredths(totals, 'service_value'),
    completedVisitsWithoutValue: wholeNumber(totals, 'completed_visits_without_value'),
    expenses: { kind: 'known', totalCents: hundredths(totals, 'total_amount') },
  };
}

/** One client: GET /v1/reports/clients. Expenses are not linked to a client. */
async function loadClientFigures(
  requests: OrganizationRequests,
  query: ReportQuery,
  clientId: number,
): Promise<ReportFigures> {
  const report = asRow(await requests.read<unknown>(`/v1/reports/clients?${periodParameters(query)}`));
  const row = findRow(report.clients, 'client_id', clientId);
  if (row === null) {
    return emptyFigures(0);
  }
  return {
    completedVisitCount: wholeNumber(row, 'completed_visit_count'),
    plannedVisitCount: wholeNumber(row, 'planned_visit_count'),
    cancelledVisitCount: wholeNumber(row, 'cancelled_visit_count'),
    partialWeekPlannedVisitCount: wholeNumber(row, 'partial_week_planned_visit_count'),
    completedMinutes: wholeNumber(row, 'completed_minutes'),
    completedVisitsWithoutDuration: wholeNumber(row, 'completed_visits_without_duration'),
    plannedMinutes: wholeNumber(row, 'planned_minutes'),
    plannedVisitsWithoutDuration: wholeNumber(row, 'planned_visits_without_duration'),
    distanceHundredths: hundredths(row, 'distance_km'),
    completedVisitsWithoutDistance: wholeNumber(row, 'completed_visits_without_distance'),
    distanceSources: null,
    serviceValueCents: hundredths(row, 'service_value'),
    completedVisitsWithoutValue: wholeNumber(row, 'completed_visits_without_value'),
    expenses: { kind: 'not-by-filter' },
  };
}

/**
 * One service: the service rows of GET /v1/reports/work-hours, /mileage and /revenue. None of
 * them counts cancelled visits per service, and expenses are not linked to a service.
 */
async function loadServiceFigures(
  requests: OrganizationRequests,
  query: ReportQuery,
  serviceId: number,
): Promise<ReportFigures> {
  const period = periodParameters(query);
  const work = asRow(await requests.read<unknown>(`/v1/reports/work-hours?${period}`));
  const mileage = asRow(await requests.read<unknown>(`/v1/reports/mileage?${period}`));
  const revenue = asRow(await requests.read<unknown>(`/v1/reports/revenue?${period}`));
  const workRow = findRow(work.services, 'service_id', serviceId);
  const mileageRow = findRow(mileage.services, 'service_id', serviceId);
  const revenueRow = findRow(revenue.services, 'service_id', serviceId);

  const figures = emptyFigures(null);
  if (workRow !== null) {
    figures.completedVisitCount = wholeNumber(workRow, 'completed_visit_count');
    figures.plannedVisitCount = wholeNumber(workRow, 'planned_visit_count');
    figures.partialWeekPlannedVisitCount = wholeNumber(workRow, 'partial_week_planned_visit_count');
    figures.completedMinutes = wholeNumber(workRow, 'completed_minutes');
    figures.completedVisitsWithoutDuration = wholeNumber(workRow, 'completed_visits_without_duration');
    figures.plannedMinutes = wholeNumber(workRow, 'planned_minutes');
    figures.plannedVisitsWithoutDuration = wholeNumber(workRow, 'planned_visits_without_duration');
  }
  if (mileageRow !== null) {
    figures.distanceHundredths = hundredths(mileageRow, 'distance_km');
    figures.completedVisitsWithoutDistance = wholeNumber(mileageRow, 'completed_visits_without_distance');
  }
  if (revenueRow !== null) {
    figures.serviceValueCents = hundredths(revenueRow, 'service_value');
    figures.completedVisitsWithoutValue = wholeNumber(revenueRow, 'completed_visits_without_value');
  }
  return figures;
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpReportGateway(organizationId: number): ReportGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    // No endpoint limits a report by a client and a service at the same time.
    combinedFilter: false,

    // The backend lists only active clients and services, so archived ones are not offered.
    async loadOptions(): Promise<ReportOptions> {
      const clientRows = asRows(await requests.read<unknown>('/v1/clients'));
      const serviceRows = asRows(await requests.read<unknown>('/v1/services'));
      // Only the id and the name are kept; contact details are dropped here.
      const clients: CalendarName[] = [];
      for (const row of clientRows) {
        if (!isValidId(row.id) || typeof row.first_name !== 'string' || typeof row.last_name !== 'string') {
          throw new VisitGatewayError('unavailable');
        }
        clients.push({ id: row.id, name: `${row.first_name} ${row.last_name}`, archived: false });
      }
      const services: CalendarName[] = [];
      for (const row of serviceRows) {
        if (!isValidId(row.id) || typeof row.name !== 'string') {
          throw new VisitGatewayError('unavailable');
        }
        services.push({ id: row.id, name: row.name, archived: false });
      }
      return { clients, services };
    },

    async loadFigures(query: ReportQuery): Promise<ReportFigures> {
      if (query.clientId !== null && query.serviceId !== null) {
        throw new VisitGatewayError('invalid');
      }
      if (query.clientId !== null) {
        if (!isValidId(query.clientId)) {
          throw new VisitGatewayError('invalid');
        }
        return loadClientFigures(requests, query, query.clientId);
      }
      if (query.serviceId !== null) {
        if (!isValidId(query.serviceId)) {
          throw new VisitGatewayError('invalid');
        }
        return loadServiceFigures(requests, query, query.serviceId);
      }
      return loadSummary(requests, `period=custom&${periodParameters(query)}`);
    },

    async exportReport(query: ReportQuery) {
      // The export covers the whole organization. It is never offered as a limited report.
      if (query.clientId !== null || query.serviceId !== null) {
        throw new VisitGatewayError('invalid');
      }
      const content = await requests.download(`/v1/reports/export?period=custom&${periodParameters(query)}`);
      // An empty body or a page of another type, for example from a proxy, is never saved as a report.
      if (content.size === 0 || !content.type.startsWith(EXPORT_MEDIA_TYPE)) {
        throw new VisitGatewayError('unavailable');
      }
      return { fileName: EXPORT_FILE_NAME, content };
    },
  };
}

/** Alias reporting is unavailable until backend report contracts are privacy reviewed. */
export function createHttpAliasReportGateway(organizationId: number): ReportGateway {
  const aliasClients = createHttpAliasClientGateway(organizationId);
  return {
    isPreview: false,
    combinedFilter: false,
    async loadOptions(): Promise<ReportOptions> {
      const records = await aliasClients.loadClients();
      const clients: CalendarName[] = [];
      for (const record of records) {
        if (!record.archived) {
          clients.push({ id: record.id, name: record.nickname, archived: false });
        }
      }
      return { clients, services: [] };
    },
    async loadFigures(): Promise<ReportFigures> {
      throw new VisitGatewayError('unavailable');
    },
    exportReport: null,
  };
}
