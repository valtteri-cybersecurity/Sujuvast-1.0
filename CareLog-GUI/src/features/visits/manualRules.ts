// Rules of a completed visit entered by hand. They mirror the backend checks; the backend stays authoritative.
import type {
  ClientOption,
  CompletedVisitRequest,
  ExtraCostDraft,
  FieldErrors,
  ManualCompletionDraft,
  PlannedVisitSummary,
  RouteLegDraft,
  ServiceOption,
  VisitTripRequest,
} from '../../types/visit';
import { TRIP_PREFIX, buildTrip, checkMoment, defaultEndMoment, momentFrom, toMinute } from './completionRules';
import { centsToDecimal, decimalInCents, formatPriceInput, hasNullCharacter, isTextTooLong } from './visitRules';
import { dateInVisitZone, isCalendarDate, timeInVisitZone } from './visitTime';

/** The fields in the order they are shown, so the first invalid one can be focused. */
export const manualFieldIds = {
  clientId: 'manual-client',
  serviceId: 'manual-service',
  price: 'visit-price',
  date: 'manual-date',
  startTime: 'manual-start',
  endTime: 'manual-end',
  note: 'visit-note',
};

// Each row needs a stable key, also after rows before it are removed.
let lastCostKey = 0;

export function createExtraCost(): ExtraCostDraft {
  lastCostKey += 1;
  return { key: lastCostKey, amount: '', description: '' };
}

export function countFilledCosts(costs: ExtraCostDraft[]): number {
  let count = 0;
  for (const cost of costs) {
    if (cost.amount.trim() || cost.description.trim()) {
      count += 1;
    }
  }
  return count;
}

export function createEmptyManualDraft(now: Date): ManualCompletionDraft {
  return {
    clientId: '',
    serviceId: '',
    price: '',
    date: dateInVisitZone(now),
    startTime: '',
    endTime: '',
    endInstant: '',
    endEdited: false,
    costs: [createExtraCost()],
  };
}

function findService(services: ServiceOption[], serviceId: string): ServiceOption | null {
  for (const service of services) {
    if (String(service.id) === serviceId) {
      return service;
    }
  }
  return null;
}

function serviceMinutes(services: ServiceOption[], serviceId: string): number | null {
  const service = findService(services, serviceId);
  if (!service) {
    return null;
  }
  const minutes = service.defaultDurationMinutes;
  if (typeof minutes === 'number' && Number.isInteger(minutes) && minutes > 0) {
    return minutes;
  }
  return null;
}

/** The service and its price that choosing a client fills in, while no service is chosen yet. */
export function clientDefaults(
  client: ClientOption | null,
  draft: ManualCompletionDraft,
  services: ServiceOption[],
): Partial<ManualCompletionDraft> {
  if (!client || draft.serviceId || client.defaultServiceId === undefined) {
    return {};
  }
  const service = findService(services, String(client.defaultServiceId));
  if (!service) {
    return {};
  }
  return { serviceId: String(service.id), price: formatPriceInput(service.defaultHourlyRate) };
}

export interface ManualEnd {
  endTime: string;
  endInstant: string;
}

/**
 * The end offered before the user sets it. The usual length of the service stands for the
 * planned length, so the existing order applies: the start plus the length when that has
 * passed, else now for a visit of today, else nothing. The end stays on the same day.
 */
export function manualDefaultEnd(draft: ManualCompletionDraft, services: ServiceOption[], now: Date): ManualEnd {
  const start = momentFrom(draft.date, draft.startTime, '');
  const minutes = serviceMinutes(services, draft.serviceId);
  const end = defaultEndMoment(draft.date, start, minutes, null, now);
  if (end.instant === null || start === null) {
    return { endTime: '', endInstant: '' };
  }
  const minute = toMinute(end.instant);
  if (dateInVisitZone(minute) !== draft.date || minute.getTime() <= start.getTime()) {
    return { endTime: '', endInstant: '' };
  }
  return { endTime: timeInVisitZone(minute), endInstant: minute.toISOString() };
}

/** The duration in minutes, or null while the times do not make a valid period. */
export function calculateManualMinutes(draft: ManualCompletionDraft): number | null {
  const start = momentFrom(draft.date, draft.startTime, '');
  const end = momentFrom(draft.date, draft.endTime, draft.endInstant);
  if (start === null || end === null || end.getTime() <= start.getTime()) {
    return null;
  }
  return Math.round((end.getTime() - start.getTime()) / 60000);
}

/** A planned visit of the same client on the same day, which the user may mean instead. */
export function findSamePlannedVisit(
  visits: PlannedVisitSummary[],
  clientId: string,
  date: string,
): PlannedVisitSummary | null {
  if (!clientId || !isCalendarDate(date)) {
    return null;
  }
  for (const visit of visits) {
    if (String(visit.clientId) !== clientId) {
      continue;
    }
    let plannedDay = visit.plannedDate;
    if (visit.plannedAt) {
      const instant = new Date(visit.plannedAt);
      if (!Number.isNaN(instant.getTime())) {
        plannedDay = dateInVisitZone(instant);
      }
    }
    if (plannedDay === date) {
      return visit;
    }
  }
  return null;
}

interface ManualResult {
  errors: FieldErrors;
  request: CompletedVisitRequest | null;
  /** Null when no trip is sent. */
  trip: VisitTripRequest | null;
}

/**
 * Builds the request of a visit saved directly as completed. Only the fields the backend
 * accepts are sent; the distance is never sent here, because the trip is saved separately.
 */
export function buildManualCompletion(
  draft: ManualCompletionDraft,
  note: string,
  services: ServiceOption[],
  now: Date,
  tripLegs: RouteLegDraft[] | null,
): ManualResult {
  const errors: FieldErrors = {};

  if (!draft.clientId) {
    errors[manualFieldIds.clientId] = 'Valitse asiakas.';
  }
  const service = findService(services, draft.serviceId);
  if (!service) {
    errors[manualFieldIds.serviceId] = 'Valitse palvelu.';
  }

  // As in planning, the shown price is sent; it may be empty only for a service without a rate.
  let price: string | undefined;
  if (draft.price.trim()) {
    const cents = decimalInCents(draft.price);
    if (cents === null) {
      errors[manualFieldIds.price] = 'Anna hinta euroina, esimerkiksi 32,50.';
    } else {
      price = centsToDecimal(cents);
    }
  } else if (service && service.defaultHourlyRate !== null) {
    errors[manualFieldIds.price] = 'Anna hinta euroina, esimerkiksi 32,50.';
  }

  let start: Date | null = null;
  let end: Date | null = null;
  if (!isCalendarDate(draft.date)) {
    errors[manualFieldIds.date] = 'Valitse päivämäärä.';
  } else if (draft.date > dateInVisitZone(now)) {
    errors[manualFieldIds.date] = 'Päivä ei voi olla tulevaisuudessa.';
  } else {
    start = checkMoment(
      draft.date,
      draft.startTime,
      { date: manualFieldIds.date, time: manualFieldIds.startTime },
      {
        date: 'Valitse päivämäärä.',
        time: 'Anna alkamisaika, esimerkiksi 09:00.',
        future: 'Alkamisaika ei voi olla tulevaisuudessa.',
      },
      now,
      errors,
    );
    end = checkMoment(
      draft.date,
      draft.endTime,
      { date: manualFieldIds.date, time: manualFieldIds.endTime },
      {
        date: 'Valitse päivämäärä.',
        time: 'Anna päättymisaika, esimerkiksi 15:00.',
        future: 'Päättymisaika ei voi olla tulevaisuudessa.',
      },
      now,
      errors,
      draft.endInstant,
    );
  }
  if (start !== null && end !== null && end.getTime() <= start.getTime()) {
    errors[manualFieldIds.endTime] = 'Päättymisajan on oltava alkamisajan jälkeen.';
  }

  if (hasNullCharacter(note)) {
    errors[manualFieldIds.note] = 'Muistiinpanossa on merkki, jota ei voi tallentaa.';
  } else if (isTextTooLong(note)) {
    errors[manualFieldIds.note] = 'Muistiinpano on liian pitkä.';
  }

  let trip: VisitTripRequest | null = null;
  if (tripLegs !== null) {
    const built = buildTrip(tripLegs, TRIP_PREFIX);
    for (const [field, message] of Object.entries(built.errors)) {
      errors[field] = message;
    }
    trip = built.request;
  }

  if (Object.keys(errors).length > 0 || !service || start === null || end === null) {
    return { errors, request: null, trip: null };
  }

  const request: CompletedVisitRequest = {
    client_id: Number(draft.clientId),
    service_id: service.id,
    started_at: start.toISOString(),
    ended_at: end.toISOString(),
  };
  if (price !== undefined) {
    request.price = price;
  }
  if (note.trim()) {
    request.note = note;
  }
  return { errors, request, trip };
}

