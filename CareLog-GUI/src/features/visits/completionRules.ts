// Rules of the completion view. They mirror the backend checks; the backend stays authoritative.
import type {
  CompletionDraft,
  FieldErrors,
  PlannedVisitSummary,
  RouteLegDraft,
  ServiceOption,
  TripLegRequest,
  VisitCompletionRequest,
  VisitOptions,
  VisitTripRequest,
} from '../../types/visit';
import { createEmptyManualDraft } from './manualRules';
import {
  MAXIMUM_LOCATION_LENGTH,
  centsToDecimal,
  createEmptyRouteSelection,
  decimalInCents,
  hasNullCharacter,
  isEmptyLeg,
  isTextTooLong,
} from './visitRules';
import { dateInVisitZone, isCalendarDate, parseTime, timeInVisitZone, toInstant } from './visitTime';

const MAXIMUM_DISTANCE_CENTS = 9999999999;
export const MAXIMUM_RECEIPT_BYTES = 10 * 1024 * 1024;
const WEEKDAYS = ['Su', 'Ma', 'Ti', 'Ke', 'To', 'Pe', 'La'];
const DAY_MS = 86400000;

/** The fields in the order they are shown, so the first invalid one can be focused. */
export const completionFieldIds = {
  visit: 'complete-visit',
  startDate: 'complete-start-date',
  startTime: 'complete-start',
  endDate: 'complete-end-date',
  endTime: 'complete-end',
  note: 'visit-note',
};

export function legFieldId(prefix: string, key: number, part: 'from' | 'to' | 'distance'): string {
  return `${prefix}-${key}-${part}`;
}

/** A copy of the errors without those of the legs that were removed. */
export function withoutRemovedLegErrors(
  errors: FieldErrors,
  oldLegs: RouteLegDraft[],
  newLegs: RouteLegDraft[],
  prefix: string,
): FieldErrors {
  const remaining: FieldErrors = { ...errors };
  for (const oldLeg of oldLegs) {
    let isKept = false;
    for (const leg of newLegs) {
      if (leg.key === oldLeg.key) {
        isKept = true;
      }
    }
    if (!isKept) {
      delete remaining[legFieldId(prefix, oldLeg.key, 'from')];
      delete remaining[legFieldId(prefix, oldLeg.key, 'to')];
      delete remaining[legFieldId(prefix, oldLeg.key, 'distance')];
    }
  }
  return remaining;
}

export function createEmptyCompletionDraft(now: Date): CompletionDraft {
  return {
    visitId: '',
    chosenVisit: null,
    startDate: '',
    startTime: '',
    startInstant: '',
    endDate: dateInVisitZone(now),
    endTime: timeInVisitZone(now),
    endInstant: '',
    endEdited: false,
    note: '',
    receiptName: '',
    route: createEmptyRouteSelection(),
    tripConfirmed: true,
    manual: false,
    manualDraft: createEmptyManualDraft(now),
  };
}

function plannedInstant(visit: PlannedVisitSummary): Date | null {
  if (!visit.plannedAt) {
    return null;
  }
  const instant = new Date(visit.plannedAt);
  if (Number.isNaN(instant.getTime())) {
    return null;
  }
  return instant;
}

/** Why the default end is what it is. */
export type DefaultEndSource = 'planned' | 'now' | 'service' | 'no-start' | 'no-duration' | 'planned-future';

export interface DefaultEnd {
  endDate: string;
  endTime: string;
  source: DefaultEndSource;
}

function isPositiveMinutes(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0;
}

/** The planned length of the visit, or null when the plan has none. */
export function plannedMinutesOf(visit: PlannedVisitSummary | null): number | null {
  if (visit && isPositiveMinutes(visit.plannedDurationMinutes)) {
    return visit.plannedDurationMinutes;
  }
  return null;
}

/** The usual length of the service of the visit, or null when it has none. */
export function serviceMinutesOf(visit: PlannedVisitSummary | null, services: ServiceOption[]): number | null {
  if (!visit) {
    return null;
  }
  for (const service of services) {
    if (service.id === visit.serviceId && isPositiveMinutes(service.defaultDurationMinutes)) {
      return service.defaultDurationMinutes;
    }
  }
  return null;
}

/** The moment without seconds, as the times are shown and stored. */
export function toMinute(instant: Date): Date {
  return new Date(Math.floor(instant.getTime() / 60000) * 60000);
}

/** A default end with the exact moment behind it, or no moment when the end is left empty. */
export interface DefaultEndMoment {
  instant: Date | null;
  source: DefaultEndSource;
}

/**
 * The end offered before the user changes it, in this order:
 * 1. The start plus the planned length, when the plan has one and that moment has passed.
 * 2. Now, when the visit started today.
 * 3. On an earlier day without a planned length, the start plus the usual length of the service.
 * 4. Otherwise nothing: the user gives the end. "Now" is never used for an earlier day.
 * The minutes are added to the moment, not to the clock time, so a change to or from summer
 * time and a change of day are counted right.
 */
export function defaultEndMoment(
  startDate: string,
  start: Date | null,
  plannedMinutes: number | null,
  serviceMinutes: number | null,
  now: Date,
): DefaultEndMoment {
  const today = dateInVisitZone(now);
  if (start !== null && plannedMinutes !== null) {
    const plannedEnd = new Date(start.getTime() + plannedMinutes * 60000);
    if (plannedEnd.getTime() <= now.getTime()) {
      return { instant: plannedEnd, source: 'planned' };
    }
  }
  if (startDate === today) {
    return { instant: now, source: 'now' };
  }
  if (!isCalendarDate(startDate) || startDate > today) {
    return { instant: null, source: 'no-start' };
  }
  // The start is on an earlier day.
  if (start === null) {
    return { instant: null, source: 'no-start' };
  }
  if (plannedMinutes !== null) {
    return { instant: null, source: 'planned-future' };
  }
  if (serviceMinutes === null) {
    return { instant: null, source: 'no-duration' };
  }
  return { instant: new Date(start.getTime() + serviceMinutes * 60000), source: 'service' };
}

export interface DefaultEndWithInstant extends DefaultEnd {
  /** The exact moment of the end as an ISO string, or empty. */
  endInstant: string;
}

/** The default end of a planned visit, with the exact moment that the shown day and time stand for. */
export function defaultEndWithInstant(
  visit: PlannedVisitSummary | null,
  startDate: string,
  startTime: string,
  services: ServiceOption[],
  now: Date,
  startInstant = '',
): DefaultEndWithInstant {
  const start = momentFrom(startDate, startTime, startInstant);
  const end = defaultEndMoment(startDate, start, plannedMinutesOf(visit), serviceMinutesOf(visit, services), now);
  if (end.instant === null) {
    return { endDate: '', endTime: '', endInstant: '', source: end.source };
  }
  const minute = toMinute(end.instant);
  return {
    endDate: dateInVisitZone(minute),
    endTime: timeInVisitZone(minute),
    endInstant: minute.toISOString(),
    source: end.source,
  };
}

export function defaultEnd(
  visit: PlannedVisitSummary | null,
  startDate: string,
  startTime: string,
  services: ServiceOption[],
  now: Date,
  startInstant = '',
): DefaultEnd {
  const end = defaultEndWithInstant(visit, startDate, startTime, services, now, startInstant);
  return { endDate: end.endDate, endTime: end.endTime, source: end.source };
}

/**
 * Copies the plan of the chosen visit as the actual start. A visit planned without a
 * time keeps the time empty, so nothing is invented. The end is the default end.
 */
export function prefillFromVisit(
  visit: PlannedVisitSummary,
  services: ServiceOption[],
  now: Date,
): Partial<CompletionDraft> {
  let startDate = '';
  let startTime = '';
  let startInstant = '';
  const instant = plannedInstant(visit);
  if (instant) {
    startDate = dateInVisitZone(instant);
    startTime = timeInVisitZone(instant);
    startInstant = toMinute(instant).toISOString();
  } else if (visit.plannedDate && isCalendarDate(visit.plannedDate)) {
    startDate = visit.plannedDate;
  }
  const end = defaultEndWithInstant(visit, startDate, startTime, services, now, startInstant);
  return {
    visitId: String(visit.id),
    chosenVisit: visit,
    startDate,
    startTime,
    startInstant,
    endDate: end.endDate,
    endTime: end.endTime,
    endInstant: end.endInstant,
    endEdited: false,
  };
}

function shortDate(date: string): string {
  const day = new Date(`${date}T00:00:00Z`);
  return `${WEEKDAYS[day.getUTCDay()]} ${day.getUTCDate()}.${day.getUTCMonth() + 1}.`;
}

function isoWeekNumber(date: string): number {
  const day = new Date(`${date}T00:00:00Z`);
  // Weeks are counted by their Thursday.
  day.setUTCDate(day.getUTCDate() - ((day.getUTCDay() + 6) % 7) + 3);
  const firstThursday = new Date(Date.UTC(day.getUTCFullYear(), 0, 4));
  firstThursday.setUTCDate(firstThursday.getUTCDate() - ((firstThursday.getUTCDay() + 6) % 7) + 3);
  return 1 + Math.round((day.getTime() - firstThursday.getTime()) / (7 * DAY_MS));
}

export interface PlannedVisitLabel {
  title: string;
  client: string;
  when: string;
}

export function describePlannedVisit(visit: PlannedVisitSummary, options: VisitOptions): PlannedVisitLabel {
  let title = 'Tuntematon palvelu';
  for (const service of options.services) {
    if (service.id === visit.serviceId) {
      title = service.name;
    }
  }
  let client = 'Tuntematon asiakas';
  for (const option of options.clients) {
    if (option.id === visit.clientId) {
      client = option.name;
    }
  }

  let when = '';
  const instant = plannedInstant(visit);
  if (instant) {
    when = `${shortDate(dateInVisitZone(instant))} klo ${timeInVisitZone(instant)}`;
    if (visit.plannedDurationMinutes !== null && visit.plannedDurationMinutes > 0) {
      const end = new Date(instant.getTime() + visit.plannedDurationMinutes * 60000);
      when = `${when}–${timeInVisitZone(end)}`;
    }
  } else if (visit.plannedDate && isCalendarDate(visit.plannedDate)) {
    when = shortDate(visit.plannedDate);
  } else if (visit.plannedWeek && isCalendarDate(visit.plannedWeek)) {
    when = `Viikko ${isoWeekNumber(visit.plannedWeek)}`;
  }
  return { title, client, when };
}

export function findPlannedVisit(visits: PlannedVisitSummary[], visitId: string): PlannedVisitSummary | null {
  for (const visit of visits) {
    if (String(visit.id) === visitId) {
      return visit;
    }
  }
  return null;
}

function momentOf(date: string, time: string): Date | null {
  const minutes = parseTime(time);
  if (!isCalendarDate(date) || minutes === null) {
    return null;
  }
  return toInstant(date, minutes);
}

/** The remembered moment, while it still is exactly the shown day and time. */
function rememberedMoment(date: string, time: string, instant: string): Date | null {
  if (!instant) {
    return null;
  }
  const remembered = new Date(instant);
  if (Number.isNaN(remembered.getTime())) {
    return null;
  }
  if (dateInVisitZone(remembered) !== date || timeInVisitZone(remembered) !== time) {
    return null;
  }
  return remembered;
}

/**
 * The moment of a shown day and time. A clock time that occurs twice in the autumn means
 * the later one, unless the exact moment of a filled-in value is remembered.
 */
export function momentFrom(date: string, time: string, instant: string): Date | null {
  const remembered = rememberedMoment(date, time, instant);
  if (remembered) {
    return remembered;
  }
  return momentOf(date, time);
}

/** The actual duration in minutes, or null while the times do not make a valid period. */
export function calculateActualMinutes(draft: CompletionDraft): number | null {
  const start = momentFrom(draft.startDate, draft.startTime, draft.startInstant);
  const end = momentFrom(draft.endDate, draft.endTime, draft.endInstant);
  if (start === null || end === null || end.getTime() <= start.getTime()) {
    return null;
  }
  return Math.round((end.getTime() - start.getTime()) / 60000);
}

interface MomentIds {
  date: string;
  time: string;
}

interface MomentMessages {
  date: string;
  time: string;
  future: string;
}

export function checkMoment(
  date: string,
  time: string,
  ids: MomentIds,
  messages: MomentMessages,
  now: Date,
  errors: FieldErrors,
  rememberedInstant = '',
): Date | null {
  const dateIsValid = isCalendarDate(date);
  if (!dateIsValid) {
    errors[ids.date] = messages.date;
  }
  const minutes = parseTime(time);
  if (minutes === null) {
    errors[ids.time] = messages.time;
    return null;
  }
  if (!dateIsValid) {
    return null;
  }
  let instant = rememberedMoment(date, time, rememberedInstant);
  if (instant === null) {
    instant = toInstant(date, minutes);
  }
  if (instant === null) {
    errors[ids.time] = 'Tätä kellonaikaa ei ole valittuna päivänä (kesäaika alkaa).';
    return null;
  }
  if (instant.getTime() > now.getTime()) {
    // A day after today is the clearer mistake, otherwise the time is.
    if (date > dateInVisitZone(now)) {
      errors[ids.date] = messages.future;
    } else {
      errors[ids.time] = messages.future;
    }
    return null;
  }
  return instant;
}

/**
 * The backend refuses a null character and text that is not valid Unicode, such as a
 * lone surrogate. TextEncoder replaces such text, so it does not survive the round trip.
 */
export function isSavableText(value: string): boolean {
  if (hasNullCharacter(value)) {
    return false;
  }
  return new TextDecoder().decode(new TextEncoder().encode(value)) === value;
}

function checkLocation(value: string, emptyMessage: string): string {
  if (!value) {
    return emptyMessage;
  }
  if (Array.from(value).length > MAXIMUM_LOCATION_LENGTH) {
    return 'Paikan nimi voi olla enintään 255 merkkiä.';
  }
  if (!isSavableText(value)) {
    return 'Paikan nimessä on merkki, jota ei voi tallentaa.';
  }
  return '';
}

interface TripResult {
  errors: FieldErrors;
  /** Null when no leg was entered or a leg is invalid. */
  request: VisitTripRequest | null;
}

/**
 * Completely empty rows are ignored. A row with any value needs both places, and its
 * kilometres are optional: empty means unknown.
 */
export function buildTrip(legs: RouteLegDraft[], prefix: string): TripResult {
  const errors: FieldErrors = {};
  const sentLegs: TripLegRequest[] = [];
  let totalCents = 0;
  let lastDistanceId = '';

  for (const leg of legs) {
    if (isEmptyLeg(leg)) {
      continue;
    }
    const from = leg.from.trim();
    const to = leg.to.trim();
    const fromId = legFieldId(prefix, leg.key, 'from');
    const toId = legFieldId(prefix, leg.key, 'to');
    const distanceId = legFieldId(prefix, leg.key, 'distance');

    const fromError = checkLocation(from, 'Anna lähtöpaikka.');
    if (fromError) {
      errors[fromId] = fromError;
    }
    const toError = checkLocation(to, 'Anna määränpää.');
    if (toError) {
      errors[toId] = toError;
    }

    let distance: string | null = null;
    if (leg.distance.trim()) {
      const cents = decimalInCents(leg.distance);
      if (cents === null) {
        errors[distanceId] = 'Anna kilometrit numerona, esimerkiksi 4,8.';
      } else {
        distance = centsToDecimal(cents);
        totalCents += cents;
        lastDistanceId = distanceId;
      }
    }
    sentLegs.push({ start_location: from, destination: to, distance_km: distance });
  }

  if (totalCents > MAXIMUM_DISTANCE_CENTS) {
    errors[lastDistanceId] = 'Kilometrien yhteismäärä on liian suuri.';
  }

  if (Object.keys(errors).length > 0 || sentLegs.length === 0) {
    return { errors, request: null };
  }
  return { errors, request: { legs: sentLegs } };
}

interface CompletionResult {
  errors: FieldErrors;
  visitId: number | null;
  request: VisitCompletionRequest | null;
  /** Null when no trip is sent. */
  trip: VisitTripRequest | null;
}

export const TRIP_PREFIX = 'trip-leg';

/**
 * tripLegs are the rows of the confirmed trip, copied from what is shown, or null when
 * no trip is sent. Empty rows are left out.
 */
export function buildCompletion(
  draft: CompletionDraft,
  visits: PlannedVisitSummary[],
  now: Date,
  tripLegs: RouteLegDraft[] | null = null,
): CompletionResult {
  const errors: FieldErrors = {};

  const visit = findPlannedVisit(visits, draft.visitId);
  if (!visit) {
    errors[completionFieldIds.visit] = 'Valitse käynti.';
  }

  // The times are filled in from the chosen visit, so they are checked only after the choice.
  let start: Date | null = null;
  let end: Date | null = null;
  if (visit) {
    start = checkMoment(
      draft.startDate,
      draft.startTime,
      { date: completionFieldIds.startDate, time: completionFieldIds.startTime },
      {
        date: 'Valitse alkamispäivä.',
        time: 'Anna alkamisaika, esimerkiksi 09:00.',
        future: 'Alkamisaika ei voi olla tulevaisuudessa.',
      },
      now,
      errors,
      draft.startInstant,
    );
    end = checkMoment(
      draft.endDate,
      draft.endTime,
      { date: completionFieldIds.endDate, time: completionFieldIds.endTime },
      {
        date: 'Valitse päättymispäivä.',
        time: 'Anna päättymisaika, esimerkiksi 15:00.',
        future: 'Päättymisaika ei voi olla tulevaisuudessa.',
      },
      now,
      errors,
      draft.endInstant,
    );
  }
  if (start !== null && end !== null && end.getTime() <= start.getTime()) {
    errors[completionFieldIds.endTime] = 'Päättymisajan on oltava alkamisajan jälkeen.';
  }

  if (hasNullCharacter(draft.note)) {
    errors[completionFieldIds.note] = 'Muistiinpanossa on merkki, jota ei voi tallentaa.';
  } else if (isTextTooLong(draft.note)) {
    errors[completionFieldIds.note] = 'Muistiinpano on liian pitkä.';
  }

  let tripRequest: VisitTripRequest | null = null;
  if (tripLegs !== null) {
    const trip = buildTrip(tripLegs, TRIP_PREFIX);
    for (const [field, message] of Object.entries(trip.errors)) {
      errors[field] = message;
    }
    tripRequest = trip.request;
  }

  if (Object.keys(errors).length > 0 || !visit || start === null || end === null) {
    return { errors, visitId: null, request: null, trip: null };
  }

  const request: VisitCompletionRequest = {
    started_at: start.toISOString(),
    ended_at: end.toISOString(),
  };
  if (draft.note.trim()) {
    request.note = draft.note;
  }
  return { errors, visitId: visit.id, request, trip: tripRequest };
}

/** Checks only the name, type and size the browser reports. The content is never read. */
export function checkReceiptFile(file: { type: string; size: number }, allowDocuments: boolean): string {
  const isImage = file.type.startsWith('image/');
  const isPdf = file.type === 'application/pdf';
  if (allowDocuments && !isImage && !isPdf) {
    return 'Valitse kuva tai PDF-tiedosto.';
  }
  if (!allowDocuments && !isImage) {
    return 'Valitse kuva.';
  }
  if (file.size > MAXIMUM_RECEIPT_BYTES) {
    return 'Tiedosto on liian suuri. Enimmäiskoko on 10 Mt.';
  }
  return '';
}
