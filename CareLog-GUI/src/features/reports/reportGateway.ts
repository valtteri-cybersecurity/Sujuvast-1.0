import type { CalendarName } from '../../types/visitRecord';

/*
 * PROVISIONAL CONTRACT (GUI-08). Not yet confirmed with the backend; it changes with the PRIV
 * data model and the REP-V1 export phase.
 *
 * The backend reporting engine is the source of every figure. The page only shows what the
 * gateway returns and the difference of two returned periods; it calculates no report itself.
 *
 * Backend counterparts today, both days included, Finnish local time:
 * - GET /v1/reports/work-hours: completed and planned counts and minutes, also per service.
 * - GET /v1/reports/mileage: kilometres of completed visits, also per service.
 * - GET /v1/reports/revenue: calculated service value, also per service and per client.
 * - GET /v1/reports/expenses: expenses of the organization by category and owner only.
 * - GET /v1/reports/clients: counts, minutes, kilometres and value per client.
 * - GET /v1/reports/monthly-summary: the four reports of one month.
 * No endpoint filters by a client and a service at the same time, splits kilometres by their
 * source, links expenses to a client or a service, records received payments or exports a file.
 * The backend also counts cancelled week-only visits of a partial week apart
 * (partial_week_cancelled_visit_count); this contract has no field for them yet.
 *
 * Nothing here needs a real name, an address or a GPS coordinate: a client and a service are
 * identified by their id, and the name shown is whatever the backend gives, later an alias.
 */

/** One report request. */
export interface ReportQuery {
  /** The first day, YYYY-MM-DD, included. */
  from: string;
  /** The last day, YYYY-MM-DD, included. */
  to: string;
  clientId: number | null;
  serviceId: number | null;
}

/** Kilometres by the way they were recorded, in hundredths of a kilometre. */
export interface DistanceSources {
  gpsHundredths: number;
  manualHundredths: number;
  templateHundredths: number;
}

/**
 * The expenses of a report. Expenses are records of their own, so they are known for the whole
 * organization but not for one client or one service.
 */
export type ReportExpenses =
  | { kind: 'known'; totalCents: number }
  /** The report is limited to a client or a service, and expenses are not linked to them. */
  | { kind: 'not-by-filter' }
  /** The expenses of some visits are not known. */
  | { kind: 'unknown' };

/**
 * The figures of one period. Work time, kilometres and service value count only completed
 * visits; a visit without the needed data is counted apart, never as zero.
 */
export interface ReportFigures {
  completedVisitCount: number;
  /** Planned visits still open: a plan, not work done. */
  plannedVisitCount: number;
  /** Null when the backend cannot give it for the request, for example per service. */
  cancelledVisitCount: number | null;
  /** Visits planned only for a week that is partly outside the period: not in the planned count. */
  partialWeekPlannedVisitCount: number;
  /** Known actual minutes of the completed visits. */
  completedMinutes: number;
  completedVisitsWithoutDuration: number;
  /** Known planned minutes of the planned visits: an estimate. */
  plannedMinutes: number;
  plannedVisitsWithoutDuration: number;
  /** Known kilometres of the completed visits in hundredths. */
  distanceHundredths: number;
  completedVisitsWithoutDistance: number;
  /** Null until the backend records how each distance was measured. */
  distanceSources: DistanceSources | null;
  /**
   * Hourly price times actual duration, rounded per visit, in cents. A calculated value: not
   * invoiced and not paid money.
   */
  serviceValueCents: number;
  completedVisitsWithoutValue: number;
  expenses: ReportExpenses;
}

/** The clients and services a report can be limited to, the archived ones included. */
export interface ReportOptions {
  clients: CalendarName[];
  services: CalendarName[];
}

/** A file made by the backend for download. */
export interface ReportExportFile {
  fileName: string;
  content: Blob;
}

/** The only way the report page reaches data. Organization scope is fixed by the implementation. */
export interface ReportGateway {
  /** True when nothing comes from a server and the figures are synthetic examples. */
  readonly isPreview: boolean;
  /** False while no report can be limited by a client and a service at the same time. */
  readonly combinedFilter: boolean;
  loadOptions(): Promise<ReportOptions>;
  loadFigures(query: ReportQuery): Promise<ReportFigures>;
  /** Makes an Excel file of the report, or null while no export is available (REP-V1). */
  readonly exportReport: ((query: ReportQuery) => Promise<ReportExportFile>) | null;
}
