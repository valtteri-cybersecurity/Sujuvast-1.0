// HTTP implementation of the calendar gateway. It reads visits only; the backend cannot yet
// change every field the calendar edits. It is connected once authentication provides a
// session and the selected organization.
import type { VisitCalendarGateway } from '../features/calendar/calendarGateway';
import { decimalInCents } from '../features/visits/visitRules';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { addDays, daysBetween, isCalendarDate } from '../features/visits/visitTime';
import type { CalendarName, VisitRange, VisitRecord, VisitRecordChanges, VisitStatus } from '../types/visitRecord';
import { asRow, asRows, createOrganizationRequests, isValidId } from './organizationRequests';
import type { OrganizationRequests } from './organizationRequests';

/** The most visits the backend gives in one page. */
export const PAGE_SIZE = 100;
/** The largest offset the backend accepts. */
const MAXIMUM_OFFSET = 10000;
/** The longest period of one search: 366 days, both ends included. */
const WINDOW_DAYS = 366;
/** The most periods one load may ask for: the calendar never needs more than about three years. */
export const MAXIMUM_WINDOWS = 3;

const STATUSES: VisitStatus[] = ['planned', 'completed', 'cancelled'];

function optionalDate(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string' || !isCalendarDate(value)) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function optionalInstant(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string' || Number.isNaN(new Date(value).getTime())) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function optionalText(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function optionalMinutes(value: unknown): number | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

function priceOrNull(value: unknown): string | null {
  if (typeof value === 'string' && decimalInCents(value) !== null) {
    return value;
  }
  return null;
}

function statusOf(value: unknown): VisitStatus {
  for (const status of STATUSES) {
    if (value === status) {
      return status;
    }
  }
  throw new VisitGatewayError('unavailable');
}

/** The fields every visit response has, read and checked. */
function baseRecord(row: Record<string, unknown>, day: unknown): VisitRecord {
  if (!isValidId(row.id) || !isValidId(row.client_id) || !isValidId(row.service_id)) {
    throw new VisitGatewayError('unavailable');
  }
  const status = statusOf(row.status);
  const visitDate = optionalDate(day);
  // The backend gives one day: the completed day of a completed visit, otherwise the planned day.
  let plannedDate: string | null = null;
  let completedDate: string | null = null;
  if (status === 'completed') {
    completedDate = visitDate;
  } else {
    plannedDate = visitDate;
  }
  return {
    id: row.id,
    clientId: row.client_id,
    serviceId: row.service_id,
    status,
    plannedWeek: optionalDate(row.planned_week),
    plannedDate,
    plannedAt: optionalInstant(row.planned_at),
    plannedDurationMinutes: optionalMinutes(row.planned_duration_minutes),
    startedAt: optionalInstant(row.started_at),
    endedAt: optionalInstant(row.ended_at),
    completedDate,
    price: priceOrNull(row.price),
    distanceKm: optionalText(row.distance_km),
    // Expenses are records of their own and are not summed per visit by the backend.
    expensesCents: null,
    priority: null,
    description: null,
    note: null,
  };
}

/**
 * A row of GET /v1/visits. The search gives no priority, work description or notes, so they are
 * marked unavailable, never shown as empty.
 */
function toSearchRecord(row: Record<string, unknown>): VisitRecord {
  const record = baseRecord(row, row.visit_date);
  record.unavailableFields = ['priority', 'description', 'note'];
  return record;
}

/** GET /v1/visits/{id}: the priority and the work description are known; notes are a resource of their own. */
function toDetailRecord(row: Record<string, unknown>): VisitRecord {
  let day = row.planned_date;
  if (row.status === 'completed') {
    day = row.completed_date;
  }
  const record = baseRecord(row, day);
  if (typeof row.priority !== 'number' || !Number.isInteger(row.priority)) {
    throw new VisitGatewayError('unavailable');
  }
  record.priority = row.priority;
  record.description = optionalText(row.description);
  record.unavailableFields = ['note'];
  return record;
}

/** Splits a range into periods the backend accepts, in order. */
export function searchWindows(range: VisitRange): VisitRange[] {
  const windows: VisitRange[] = [];
  let from = range.from;
  while (from <= range.to) {
    let to = addDays(from, WINDOW_DAYS - 1);
    // Past the year 9999 the day is no calendar date; the range then ends the window.
    if (!isCalendarDate(to) || to > range.to) {
      to = range.to;
    }
    windows.push({ from, to });
    if (to === range.to) {
      break;
    }
    from = addDays(to, 1);
  }
  return windows;
}

/** Every visit of one period, page by page. A period that cannot be read whole fails. */
async function loadWindow(
  requests: OrganizationRequests,
  window: VisitRange,
  found: Map<number, VisitRecord>,
  signal: AbortSignal | undefined,
): Promise<void> {
  let offset = 0;
  while (true) {
    if (signal && signal.aborted) {
      throw new VisitGatewayError('unavailable');
    }
    const search = new URLSearchParams();
    search.set('start_date', window.from);
    search.set('end_date', window.to);
    search.set('sort', 'oldest');
    search.set('limit', String(PAGE_SIZE));
    search.set('offset', String(offset));
    const rows = asRows(await requests.read<unknown>(`/v1/visits?${search.toString()}`));
    if (signal?.aborted) {
      throw new VisitGatewayError('unavailable');
    }
    for (const row of rows) {
      const record = toSearchRecord(row);
      // A visit can come twice: a week-only plan matches two periods, or a page moved meanwhile.
      found.set(record.id, record);
    }
    if (rows.length < PAGE_SIZE) {
      return;
    }
    offset += PAGE_SIZE;
    if (offset > MAXIMUM_OFFSET) {
      // Never show part of a period as if it were all of it.
      throw new VisitGatewayError('unavailable');
    }
  }
}

function sameText(left: string | null | undefined, right: string | null): boolean {
  let normalized: string | null = null;
  if (typeof left === 'string' && left.trim() !== '') {
    normalized = left.trim();
  }
  return normalized === right;
}

function samePrice(left: string | null | undefined, right: string | null): boolean {
  let leftCents: number | null = null;
  if (typeof left === 'string' && left.trim() !== '') {
    leftCents = decimalInCents(left);
  }
  let rightCents: number | null = null;
  if (right !== null) {
    rightCents = decimalInCents(right);
  }
  return leftCents === rightCents;
}

function sameInstant(left: string | null | undefined, right: string | null): boolean {
  if (!left || !right) {
    return !left && !right;
  }
  return new Date(left).getTime() === new Date(right).getTime();
}

/**
 * The backend can change the plan of a visit (PATCH /v1/visits/{id}) but not its client, price,
 * note or actual times. A change of those is refused before anything is sent, so it is never
 * dropped silently. A value equal to the stored one is no change.
 */
function checkUnsupportedChanges(changes: VisitRecordChanges, current: VisitRecord) {
  if (changes.clientId !== undefined && changes.clientId !== current.clientId) {
    throw new VisitGatewayError('invalid');
  }
  if (changes.price !== undefined && !samePrice(changes.price, current.price)) {
    throw new VisitGatewayError('invalid');
  }
  if (changes.note !== undefined && !sameText(changes.note, current.note)) {
    throw new VisitGatewayError('invalid');
  }
  if (changes.startedAt !== undefined && !sameInstant(changes.startedAt, current.startedAt)) {
    throw new VisitGatewayError('invalid');
  }
  if (changes.endedAt !== undefined && !sameInstant(changes.endedAt, current.endedAt)) {
    throw new VisitGatewayError('invalid');
  }
}

function patchBody(changes: VisitRecordChanges, current: VisitRecord): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (changes.serviceId !== undefined && changes.serviceId !== current.serviceId) {
    body.service_id = changes.serviceId;
  }
  // The plan fields exist only for a planned visit.
  if (current.status !== 'planned') {
    return body;
  }
  if (changes.plannedWeek !== undefined) {
    body.planned_week = changes.plannedWeek;
  }
  if (changes.plannedDate !== undefined) {
    body.planned_date = changes.plannedDate;
  }
  if (changes.plannedAt !== undefined) {
    body.planned_at = changes.plannedAt;
  }
  if (changes.plannedDurationMinutes !== undefined) {
    body.planned_duration_minutes = changes.plannedDurationMinutes;
  }
  if (changes.priority !== undefined) {
    body.priority = changes.priority;
  }
  if (changes.description !== undefined) {
    let description: string | null = null;
    if (typeof changes.description === 'string' && changes.description.trim() !== '') {
      description = changes.description;
    }
    body.description = description;
  }
  return body;
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpVisitCalendarGateway(organizationId: number): VisitCalendarGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    loadsEveryVisit: false,

    async loadVisits(range: VisitRange, signal?: AbortSignal) {
      if (!isCalendarDate(range.from) || !isCalendarDate(range.to) || range.from > range.to) {
        throw new VisitGatewayError('invalid');
      }
      // A range from an edited address can be centuries long; it is refused before any request.
      if (daysBetween(range.from, range.to) >= MAXIMUM_WINDOWS * WINDOW_DAYS) {
        throw new VisitGatewayError('invalid');
      }
      const windows = searchWindows(range);
      const found = new Map<number, VisitRecord>();
      for (const window of windows) {
        await loadWindow(requests, window, found, signal);
      }
      const visits: VisitRecord[] = [];
      for (const record of found.values()) {
        visits.push(record);
      }
      return visits;
    },

    async loadVisit(visitId: number) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(visitId)) {
        return null;
      }
      let row: unknown;
      try {
        row = await requests.read<unknown>(`/v1/visits/${visitId}`);
      } catch (error) {
        if (error instanceof VisitGatewayError && error.kind === 'not-found') {
          return null;
        }
        throw error;
      }
      return toDetailRecord(asRow(row));
    },

    async loadOptions() {
      const clientRows = asRows(await requests.read<unknown>('/v1/alias-clients'));
      const serviceRows = asRows(await requests.read<unknown>('/v1/services'));
      // Sujuvast 1.0 names a client only by the nickname; nothing else of a client is kept.
      const clients: CalendarName[] = [];
      for (const row of clientRows) {
        if (!isValidId(row.id) || typeof row.nickname !== 'string' || typeof row.archived !== 'boolean') {
          throw new VisitGatewayError('unavailable');
        }
        clients.push({ id: row.id, name: row.nickname, archived: row.archived });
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

    async updateVisit(visitId: number, changes: VisitRecordChanges) {
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      const current = toDetailRecord(
        asRow(await requests.read<unknown>(`/v1/visits/${visitId}`))
      );
      checkUnsupportedChanges(changes, current);
      const body = patchBody(changes, current);
      if (Object.keys(body).length === 0) {
        return;
      }
      await requests.write<unknown>(`/v1/visits/${visitId}`, 'PATCH', body);
    },

    async cancelVisit(visitId: number) {
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<unknown>(`/v1/visits/${visitId}/cancel`, 'POST', undefined);
    },

    deleteVisit: null,
  };
}

export const createHttpCalendarGateway = createHttpVisitCalendarGateway;
