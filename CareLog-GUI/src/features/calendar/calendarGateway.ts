import type { CalendarOptions, VisitRecord, VisitRecordChanges } from '../../types/visitRecord';

/**
 * The only way the calendar and the visit search reach data. Organization scope is fixed by the
 * implementation. Backend counterparts: GET /v1/planning/week (one week, no cancelled visits),
 * GET /v1/clients/{id}/visits (one client, status and date filters), PATCH /v1/visits/{id} and
 * POST /v1/visits/{id}/cancel. There is no endpoint for every visit of every client, so only the
 * preview implements loadVisits for now.
 */
export interface VisitCalendarGateway {
  /** True when nothing is sent to a server. The views say so after a change. */
  readonly isPreview: boolean;
  /** Every visit of the data source in any state. The views filter and count them. */
  loadVisits(): Promise<VisitRecord[]>;
  /** Every client and service by name, the archived ones included. */
  loadOptions(): Promise<CalendarOptions>;
  updateVisit(visitId: number, changes: VisitRecordChanges): Promise<void>;
  /** Marks a planned visit as cancelled. The visit itself is kept. */
  cancelVisit(visitId: number): Promise<void>;
  /** Removes a visit for good. Only the development preview can; the backend has no such endpoint. */
  readonly deleteVisit: ((visitId: number) => Promise<void>) | null;
}
