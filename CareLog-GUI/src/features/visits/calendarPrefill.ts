// How the calendar opens the visit forms: the address names the mode and a visit by its id, and
// the forms are filled in from that visit. Nothing is kept in the browser storage.
import { weekStartOf } from '../calendar/calendarDates';
import { visitDay, visitEnd, visitStart } from '../calendar/calendarRules';
import type { VisitRecord, VisitRecordChanges } from '../../types/visitRecord';
import type {
  CompletedVisitRequest,
  ManualCompletionDraft,
  PlanExtras,
  PlannedVisitRequest,
  PlannedVisitSummary,
  VisitDraft,
  VisitMode,
} from '../../types/visit';
import { parseRecordId } from '../directory/directoryRules';
import { createEmptyManualDraft } from './manualRules';
import { NORMAL_PRIORITY, createEmptyDraft, formatPriceInput } from './visitRules';
import { isCalendarDate, timeInVisitZone } from './visitTime';

export interface FormRequest {
  mode: VisitMode | null;
  /** The visit whose plan or completed details are edited. */
  editId: number | null;
  /** The visit copied as the base of a new one. */
  copyId: number | null;
  /** The planned visit to mark completed. */
  completeId: number | null;
  /** The day chosen in the calendar for a new visit. */
  date: string | null;
  /** The calendar parameters to return to after a save, or null when not opened from the calendar. */
  returnTo: string | null;
}

function parseId(value: string | null): number | null {
  if (value === null) {
    return null;
  }
  return parseRecordId(value);
}

export function readFormRequest(params: URLSearchParams): FormRequest {
  let mode: VisitMode | null = null;
  const modeName = params.get('tila');
  if (modeName === 'pika') {
    mode = 'quick';
  } else if (modeName === 'laaja') {
    mode = 'detailed';
  } else if (modeName === 'toteutunut') {
    mode = 'complete';
  }
  let date: string | null = null;
  const dateText = params.get('pvm');
  if (dateText !== null && isCalendarDate(dateText)) {
    date = dateText;
  }
  return {
    mode,
    editId: parseId(params.get('muokkaa')),
    copyId: parseId(params.get('kopioi')),
    completeId: parseId(params.get('kaynti')),
    date,
    returnTo: params.get('palaa'),
  };
}

/**
 * The plan of a visit as a draft of the detailed view. A copy leaves the day empty, so that the
 * new visit gets a day of its own.
 */
export function draftFromVisit(visit: VisitRecord, keepDate: boolean): VisitDraft {
  const draft = createEmptyDraft();
  draft.clientId = String(visit.clientId);
  draft.serviceId = String(visit.serviceId);
  draft.price = formatPriceInput(visit.price);
  draft.dateChoice = 'other';
  draft.otherDate = '';
  if (keepDate) {
    draft.otherDate = visitDay(visit) || '';
  }
  const start = visitStart(visit);
  if (start) {
    draft.startTime = timeInVisitZone(start);
  }
  const end = visitEnd(visit);
  if (end) {
    draft.endTime = timeInVisitZone(end);
  }
  if (visit.note) {
    draft.note = visit.note;
  }
  return draft;
}

/** The priority and the work description of a visit for the additional options. */
export function extrasFromVisit(visit: VisitRecord): Partial<PlanExtras> {
  let description = '';
  if (visit.description) {
    description = visit.description;
  }
  // A visit whose priority is not known starts from the usual one in the form.
  let priority = NORMAL_PRIORITY;
  if (visit.priority !== null) {
    priority = visit.priority;
  }
  return { priority, description };
}

/** The completed details of a visit as a draft of the manual completion. */
export function manualDraftFromVisit(visit: VisitRecord, now: Date): ManualCompletionDraft {
  const draft = createEmptyManualDraft(now);
  draft.clientId = String(visit.clientId);
  draft.serviceId = String(visit.serviceId);
  draft.price = formatPriceInput(visit.price);
  const day = visitDay(visit);
  if (day) {
    draft.date = day;
  }
  const start = visitStart(visit);
  if (start) {
    draft.startTime = timeInVisitZone(start);
  }
  const end = visitEnd(visit);
  if (end) {
    draft.endTime = timeInVisitZone(end);
    draft.endInstant = end.toISOString();
    draft.endEdited = true;
  }
  return draft;
}

/** The fields of a planned visit that the completion view uses. */
export function toPlannedSummary(visit: VisitRecord): PlannedVisitSummary {
  return {
    id: visit.id,
    clientId: visit.clientId,
    serviceId: visit.serviceId,
    plannedWeek: visit.plannedWeek,
    plannedDate: visit.plannedDate,
    plannedAt: visit.plannedAt,
    plannedDurationMinutes: visit.plannedDurationMinutes,
    price: visit.price,
  };
}

/** The changes of an edited plan. Every field of the form is given, so a cleared one is cleared. */
export function plannedChanges(request: PlannedVisitRequest): VisitRecordChanges {
  const changes: VisitRecordChanges = {
    clientId: request.client_id,
    serviceId: request.service_id,
    plannedDate: request.planned_date,
    plannedWeek: weekStartOf(request.planned_date),
    plannedAt: request.planned_at,
    plannedDurationMinutes: null,
    price: null,
    priority: NORMAL_PRIORITY,
    description: null,
    note: null,
  };
  if (request.planned_duration_minutes !== undefined) {
    changes.plannedDurationMinutes = request.planned_duration_minutes;
  }
  if (request.price !== undefined) {
    changes.price = request.price;
  }
  if (request.priority !== undefined) {
    changes.priority = request.priority;
  }
  if (request.description !== undefined) {
    changes.description = request.description;
  }
  if (request.note !== undefined) {
    changes.note = request.note;
  }
  return changes;
}

/** The changes of edited completed details. */
export function completedChanges(request: CompletedVisitRequest): VisitRecordChanges {
  const changes: VisitRecordChanges = {
    clientId: request.client_id,
    serviceId: request.service_id,
    startedAt: request.started_at,
    endedAt: request.ended_at,
    price: null,
    note: null,
  };
  if (request.price !== undefined) {
    changes.price = request.price;
  }
  if (request.note !== undefined) {
    changes.note = request.note;
  }
  return changes;
}
