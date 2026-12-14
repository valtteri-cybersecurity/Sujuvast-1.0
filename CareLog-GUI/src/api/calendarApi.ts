// HTTP implementation of the calendar gateway. The backend has no list of every visit, so the
// calendar reads the visit search (GET /v1/visits) one year back and one year ahead, and the
// open plans (GET /v1/visits/planned) for the fields that the search leaves out.
import type { VisitCalendarGateway } from '../features/calendar/calendarGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { NORMAL_PRIORITY, decimalInCents } from '../features/visits/visitRules';
import { addDays, dateInVisitZone } from '../features/visits/visitTime';
import type { CalendarName, VisitRecord, VisitRecordChanges, VisitStatus } from '../types/visitRecord';
import { asRow, asRows, createOrganizationRequests, isValidId, textOrNull } from './organizationRequests';
import type { OrganizationRequests } from './organizationRequests';

// The limits of the visit search: at most 100 rows a page, an offset of at most 10 000 and a
// range of at most 366 days.
const PAGE_SIZE = 100;
const MAXIMUM_OFFSET = 10000;
const RANGE_DAYS = 365;

const statuses: VisitStatus[] = ['planned', 'completed', 'cancelled'];

function integerOrNull(value: unknown): number | null {
  if (typeof value === 'number' && Number.isInteger(value)) {
    return value;
  }
  return null;
}

// A price that is not a plain decimal is not shown, so no result is counted from it.
function priceOrNull(value: unknown): string | null {
  if (typeof value === 'string' && decimalInCents(value) !== null) {
    return value;
  }
  return null;
}

function statusOf(value: unknown): VisitStatus {
  for (const status of statuses) {
    if (value === status) {
      return status;
    }
  }
  throw new VisitGatewayError('unavailable');
}

/** A row of the visit search. The search has no priority, description or note. */
function toVisitRecord(row: Record<string, unknown>): VisitRecord {
  if (!isValidId(row.id) || !isValidId(row.client_id) || !isValidId(row.service_id)) {
    throw new VisitGatewayError('unavailable');
  }
  const status = statusOf(row.status);
  // The search day of a completed visit is the day it was done; the calendar reads that from
  // the start time, so only a plan keeps the day as its planned day.
  let plannedDate: string | null = null;
  if (status !== 'completed') {
    plannedDate = textOrNull(row.visit_date);
  }
  let distance: string | null = null;
  if (typeof row.distance_km === 'string') {
    distance = row.distance_km;
  }
  return {
    id: row.id,
    clientId: row.client_id,
    serviceId: row.service_id,
    status,
    plannedWeek: textOrNull(row.planned_week),
    plannedDate,
    plannedAt: textOrNull(row.planned_at),
    plannedDurationMinutes: integerOrNull(row.planned_duration_minutes),
    startedAt: textOrNull(row.started_at),
    endedAt: textOrNull(row.ended_at),
    price: priceOrNull(row.price),
    distanceKm: distance,
    expensesCents: null,
    priority: NORMAL_PRIORITY,
    description: null,
    note: null,
  };
}

/** One visit as GET /v1/visits/{id} returns it. */
function toSingleVisitRecord(row: Record<string, unknown>): VisitRecord {
  const record = toVisitRecord({ ...row, visit_date: row.planned_date });
  const priority = integerOrNull(row.priority);
  if (priority !== null) {
    record.priority = priority;
  }
  record.description = textOrNull(row.description);
  return record;
}

async function searchRange(requests: OrganizationRequests, startDate: string, endDate: string) {
  const rows: Record<string, unknown>[] = [];
  let offset = 0;
  while (true) {
    const query = new URLSearchParams({
      start_date: startDate,
      end_date: endDate,
      sort: 'oldest',
      limit: String(PAGE_SIZE),
      offset: String(offset),
    });
    const page = asRows(await requests.read<unknown>(`/v1/visits?${query.toString()}`));
    for (const row of page) {
      rows.push(row);
    }
    if (page.length < PAGE_SIZE) {
      return rows;
    }
    offset += PAGE_SIZE;
    // A calendar that silently misses visits would mislead; the whole load fails instead.
    if (offset > MAXIMUM_OFFSET) {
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
export function createHttpCalendarGateway(
  organizationId: number,
  now: () => Date = () => new Date(),
): VisitCalendarGateway {
  const requests = createOrganizationRequests(organizationId);
  // The visits of the last load. An edit is checked against them.
  let known = new Map<number, VisitRecord>();

  async function currentVisit(visitId: number): Promise<VisitRecord> {
    const loaded = known.get(visitId);
    if (loaded) {
      return loaded;
    }
    return toSingleVisitRecord(asRow(await requests.read<unknown>(`/v1/visits/${visitId}`)));
  }

  return {
    isPreview: false,

    async loadVisits() {
      const today = dateInVisitZone(now());
      const past = await searchRange(requests, addDays(today, -RANGE_DAYS), today);
      const coming = await searchRange(requests, addDays(today, 1), addDays(today, RANGE_DAYS + 1));
      const plans = asRows(await requests.read<unknown>('/v1/visits/planned'));

      // A plan of a week can match both ranges; it is listed once.
      const visits = new Map<number, VisitRecord>();
      for (const row of [...past, ...coming]) {
        const record = toVisitRecord(row);
        visits.set(record.id, record);
      }
      for (const row of plans) {
        if (!isValidId(row.id)) {
          throw new VisitGatewayError('unavailable');
        }
        const record = visits.get(row.id);
        if (!record) {
          continue;
        }
        const priority = integerOrNull(row.priority);
        if (priority !== null) {
          record.priority = priority;
        }
        record.description = textOrNull(row.description);
      }
      known = visits;
      return [...visits.values()];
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
      // The id is checked before it becomes part of an address.
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      const current = await currentVisit(visitId);
      checkUnsupportedChanges(changes, current);
      const body = patchBody(changes, current);
      if (Object.keys(body).length === 0) {
        return;
      }
      await requests.write<unknown>(`/v1/visits/${visitId}`, 'PATCH', body);
      known.delete(visitId);
    },

    async cancelVisit(visitId: number) {
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<unknown>(`/v1/visits/${visitId}/cancel`, 'POST', undefined);
      known.delete(visitId);
    },

    // The backend keeps every visit; a cancelled one stays as cancelled.
    deleteVisit: null,
  };
}
