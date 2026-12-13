/** The states of a visit, as the backend names them. */
export type VisitStatus = 'planned' | 'completed' | 'cancelled';

/** A field of a visit that a data source may not give. */
export type VisitDetailField = 'priority' | 'description' | 'note';

/** Calendar days as YYYY-MM-DD, both included. */
export interface VisitRange {
  from: string;
  to: string;
}

/**
 * One visit in any state, as the calendar and the visit search show it. The fields follow the
 * backend VisitResponse schema. expensesCents and note have no field there: the expenses are
 * separate records and are summed here per visit.
 */
export interface VisitRecord {
  id: number;
  clientId: number;
  serviceId: number;
  status: VisitStatus;
  /** The Monday of the planned week as YYYY-MM-DD, or null. */
  plannedWeek: string | null;
  /** YYYY-MM-DD, or null. */
  plannedDate: string | null;
  /** UTC instant as an ISO string, or null when no time was planned. */
  plannedAt: string | null;
  plannedDurationMinutes: number | null;
  /** The actual start and end as UTC instants. Only a completed visit has them. */
  startedAt: string | null;
  endedAt: string | null;
  /**
   * The day of a completed visit as YYYY-MM-DD, used when its actual start is not known. Left
   * out by a data source that always knows the start.
   */
  completedDate?: string | null;
  /** The hourly price as a decimal string, for example 32.00, or null when there is none. */
  price: string | null;
  /** The driven kilometres as a decimal string, or null when no trip is recorded. */
  distanceKm: string | null;
  /** The expenses of the visit in cents, or null when they are not known. */
  expensesCents: number | null;
  /** 1 = urgent, 2 = normal, 3 = not urgent. Null when the data source does not give it. */
  priority: number | null;
  description: string | null;
  note: string | null;
  /**
   * The fields the data source did not give. They are null and shown as not available, never as
   * empty. Left out when every field is known.
   */
  unavailableFields?: VisitDetailField[];
}

/** The fields of a visit that an edit can change. A field left out keeps its value. */
export interface VisitRecordChanges {
  clientId?: number;
  serviceId?: number;
  plannedWeek?: string | null;
  plannedDate?: string | null;
  plannedAt?: string | null;
  plannedDurationMinutes?: number | null;
  startedAt?: string | null;
  endedAt?: string | null;
  price?: string | null;
  priority?: number;
  description?: string | null;
  note?: string | null;
}

/** A client or a service by name, the archived ones included, so that their history is found. */
export interface CalendarName {
  id: number;
  name: string;
  archived: boolean;
}

export interface CalendarOptions {
  clients: CalendarName[];
  services: CalendarName[];
}
