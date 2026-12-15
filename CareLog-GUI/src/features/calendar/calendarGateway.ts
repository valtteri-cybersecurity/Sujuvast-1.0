import type { CalendarOptions, VisitRange, VisitRecord, VisitRecordChanges } from '../../types/visitRecord';

/**
 * The only way the calendar and the visit search reach data. Organization scope is fixed by the
 * implementation. Backend counterparts: GET /v1/visits (a period of at most 366 days, 100 visits
 * a page), GET /v1/visits/{id}, GET /v1/clients and GET /v1/services. The backend cannot yet
 * change every field the calendar edits, so the HTTP implementation offers no changes.
 */
export interface VisitCalendarGateway {
  /** True when nothing is sent to a server. The views say so after a change. */
  readonly isPreview: boolean;
  /**
   * True when loadVisits gives every visit whatever the range, so the views load once. False
   * when only the visits of the range are given and every new period is loaded.
   */
  readonly loadsEveryVisit: boolean;
  /**
   * The visits whose day is in the range, and the visits planned only for a week that overlaps
   * it, each once. A source that loads every visit may give more. An aborted signal stops the
   * loading between requests.
   */
  loadVisits(range: VisitRange, signal?: AbortSignal): Promise<VisitRecord[]>;
  /** One visit by its id, or null when it is not found. Used to fill the visit forms. */
  loadVisit(visitId: number): Promise<VisitRecord | null>;
  /** Every client and service by name, the archived ones included. */
  loadOptions(): Promise<CalendarOptions>;
  /** Null while the data source cannot change visits. */
  readonly updateVisit: ((visitId: number, changes: VisitRecordChanges) => Promise<void>) | null;
  /** Marks a planned visit as cancelled. The visit itself is kept. Null when not available. */
  readonly cancelVisit: ((visitId: number) => Promise<void>) | null;
  /** Removes a visit for good. Only the development preview can; the backend has no such endpoint. */
  readonly deleteVisit: ((visitId: number) => Promise<void>) | null;
}
