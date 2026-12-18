// Input rules of the visit forms. They help the user; the backend stays authoritative.
import type {
  PlanExtras,
  PlannedVisitRequest,
  RouteLegDraft,
  RouteSelection,
  ServiceOption,
  VisitDraft,
  VisitErrors,
} from '../../types/visit';
import { addDays, dateInVisitZone, isCalendarDate, parseTime, toInstant } from './visitTime';

// The same limits as the backend: NUMERIC(10, 2) and a 65535 byte note or description.
const MAXIMUM_DECIMAL_CENTS = 9999999999;
export const MAXIMUM_TEXT_BYTES = 65535;
export const MAXIMUM_LOCATION_LENGTH = 255;
export const NORMAL_PRIORITY = 2;

export const PRIORITY_CHOICES = [
  { value: 1, label: 'Kiireellinen' },
  { value: 2, label: 'Normaali' },
  { value: 3, label: 'Ei kiireellinen' },
];

// Generic suggestions for a location. Free text is always accepted.
export const LOCATION_SUGGESTIONS = ['Koti', 'Toimisto', 'Asiakkaan luona', 'Kauppa', 'Posti'];

export const HOUR_CHOICES = [
  '08:00', '09:00', '10:00', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00',
];

export function createEmptyDraft(): VisitDraft {
  return {
    clientId: '',
    serviceId: '',
    price: '',
    dateChoice: 'today',
    otherDate: '',
    startTime: '09:00',
    endTime: '',
    note: '',
  };
}

// Each row on the screen needs a stable key, also after rows before it are removed.
let lastRowKey = 0;

export function createRouteLeg(from = ''): RouteLegDraft {
  lastRowKey += 1;
  return { key: lastRowKey, from, to: '', distance: '' };
}

/** The start of every manual route. */
export const HOME_PLACE = 'Koti';

/**
 * Nothing is chosen until the routes are known; then the home visit is. A manual route
 * starts at home and returns there.
 */
export function createEmptyRouteSelection(): RouteSelection {
  return {
    kind: 'client',
    routeId: '',
    legs: [],
    name: '',
    places: [HOME_PLACE, ''],
    includeReturn: true,
    origin: 'none',
  };
}

export function createEmptyPlanExtras(): PlanExtras {
  return { priority: NORMAL_PRIORITY, description: '', tripOn: true, route: createEmptyRouteSelection() };
}

export function isEmptyLeg(leg: RouteLegDraft): boolean {
  return !leg.from.trim() && !leg.to.trim() && !leg.distance.trim();
}

export function countFilledLegs(legs: RouteLegDraft[]): number {
  let count = 0;
  for (const leg of legs) {
    if (!isEmptyLeg(leg)) {
      count += 1;
    }
  }
  return count;
}

export function isTextTooLong(value: string): boolean {
  return new TextEncoder().encode(value).length > MAXIMUM_TEXT_BYTES;
}

/** The backend rejects a null character in any text, so the form does too. */
export function hasNullCharacter(value: string): boolean {
  return value.includes('\u0000');
}

/** True when the user has chosen a route or typed a leg; a route the view offered does not count. */
export function hasUserRoute(route: RouteSelection): boolean {
  if (route.origin !== 'user') {
    return false;
  }
  if (route.kind === 'manual') {
    return countFilledLegs(route.legs) > 0;
  }
  return route.routeId !== '';
}

/** Has the user changed anything that only the detailed view sends or shows? */
export function hasDetailedExtras(extras: PlanExtras): boolean {
  if (extras.priority !== NORMAL_PRIORITY) {
    return true;
  }
  if (extras.description.trim()) {
    return true;
  }
  return extras.tripOn && hasUserRoute(extras.route);
}

/** Accepts a decimal with a comma or a point and at most two decimals, for example 32,50. */
export function decimalInCents(value: string): number | null {
  const parts = value.trim().replace(',', '.').split('.');
  if (parts.length > 2 || parts[0] === '') {
    return null;
  }
  let decimals = '';
  if (parts.length === 2) {
    decimals = parts[1];
    if (decimals === '' || decimals.length > 2) {
      return null;
    }
  }
  const digits = parts[0] + decimals.padEnd(2, '0');
  for (const character of digits) {
    if (character < '0' || character > '9') {
      return null;
    }
  }
  const cents = Number(digits);
  if (cents > MAXIMUM_DECIMAL_CENTS) {
    return null;
  }
  return cents;
}

export function centsToDecimal(cents: number): string {
  return `${Math.floor(cents / 100)}.${String(cents % 100).padStart(2, '0')}`;
}

/**
 * The value of the work in cents: the hourly price times the hours, rounded to whole cents
 * half up, as the backend report counts it (ROUND(price * duration_minutes / 60.0, 2)).
 * Null when the price or the duration is missing or not valid.
 */
export function calculateResultCents(price: string | null, minutes: number | null): number | null {
  if (price === null || minutes === null || !Number.isInteger(minutes) || minutes <= 0) {
    return null;
  }
  const priceCents = decimalInCents(price);
  if (priceCents === null) {
    return null;
  }
  // Integers only: a remainder of half a cent or more rounds up.
  const total = priceCents * minutes;
  return Math.floor((total + 30) / 60);
}

const EURO_FORMAT = new Intl.NumberFormat('fi-FI', { style: 'currency', currency: 'EUR' });

/** For example 1234.5 euros as 1 234,50 €. */
export function formatEuros(cents: number): string {
  return EURO_FORMAT.format(cents / 100);
}

/** Shows a backend decimal string the Finnish way, for example 32.00 as 32,00. */
export function formatPriceInput(rate: string | null): string {
  if (rate === null) {
    return '';
  }
  return rate.replace('.', ',');
}

export function resolveVisitDate(draft: VisitDraft, now: Date): string {
  const today = dateInVisitZone(now);
  if (draft.dateChoice === 'today') {
    return today;
  }
  if (draft.dateChoice === 'tomorrow') {
    return addDays(today, 1);
  }
  return draft.otherDate;
}

interface BuildResult {
  errors: VisitErrors;
  request: PlannedVisitRequest | null;
}

export function buildPlannedVisit(draft: VisitDraft, services: ServiceOption[], now: Date): BuildResult {
  const errors: VisitErrors = {};

  if (!draft.clientId) {
    errors.clientId = 'Valitse asiakas.';
  }

  let service: ServiceOption | undefined;
  for (const candidate of services) {
    if (String(candidate.id) === draft.serviceId) {
      service = candidate;
    }
  }
  if (!service) {
    errors.serviceId = 'Valitse palvelu.';
  }

  // The shown price is always sent, so the saved rate is the one the user saw. It may be
  // empty only for a service without a rate, where the backend has nothing to copy.
  let price: string | undefined;
  if (draft.price.trim()) {
    const cents = decimalInCents(draft.price);
    if (cents === null) {
      errors.price = 'Anna hinta euroina, esimerkiksi 32,50.';
    } else {
      price = centsToDecimal(cents);
    }
  } else if (service && service.defaultHourlyRate !== null) {
    errors.price = 'Anna hinta euroina, esimerkiksi 32,50.';
  }

  const date = resolveVisitDate(draft, now);
  const dateIsValid = isCalendarDate(date);
  if (!dateIsValid) {
    errors.otherDate = 'Valitse päivämäärä.';
  }

  let start: Date | null = null;
  const startMinutes = parseTime(draft.startTime);
  if (startMinutes === null) {
    errors.startTime = 'Anna alkamisaika, esimerkiksi 09:00.';
  } else if (dateIsValid) {
    start = toInstant(date, startMinutes);
    if (start === null) {
      errors.startTime = 'Tätä kellonaikaa ei ole valittuna päivänä (kesäaika alkaa).';
    }
  }

  let durationMinutes: number | undefined;
  if (draft.endTime.trim()) {
    const endMinutes = parseTime(draft.endTime);
    if (endMinutes === null) {
      errors.endTime = 'Anna päättymisaika, esimerkiksi 10:00.';
    } else if (startMinutes !== null && endMinutes <= startMinutes) {
      errors.endTime = 'Päättymisajan on oltava alkamisajan jälkeen.';
    } else if (start !== null) {
      const end = toInstant(date, endMinutes);
      if (end === null) {
        errors.endTime = 'Tätä kellonaikaa ei ole valittuna päivänä (kesäaika alkaa).';
      } else {
        durationMinutes = Math.round((end.getTime() - start.getTime()) / 60000);
      }
    }
  }

  if (hasNullCharacter(draft.note)) {
    errors.note = 'Muistiinpanossa on merkki, jota ei voi tallentaa.';
  } else if (isTextTooLong(draft.note)) {
    errors.note = 'Muistiinpano on liian pitkä.';
  }

  if (Object.keys(errors).length > 0 || !service || start === null) {
    return { errors, request: null };
  }

  const request: PlannedVisitRequest = {
    client_id: Number(draft.clientId),
    service_id: service.id,
    planned_date: date,
    planned_at: start.toISOString(),
  };
  if (durationMinutes !== undefined) {
    request.planned_duration_minutes = durationMinutes;
  }
  if (price !== undefined) {
    request.price = price;
  }
  if (draft.note.trim()) {
    request.note = draft.note;
  }
  return { errors, request };
}

/** Shows minutes the Finnish way, for example 150 as 2 h 30 min. */
export function formatDuration(totalMinutes: number): string {
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours === 0) {
    return `${minutes} min`;
  }
  if (minutes === 0) {
    return `${hours} h`;
  }
  return `${hours} h ${minutes} min`;
}

/** Minutes between two times of one day, or null while they do not make a valid period. */
export function calculatePlannedMinutes(date: string, startTime: string, endTime: string): number | null {
  const startMinutes = parseTime(startTime);
  const endMinutes = parseTime(endTime);
  if (!isCalendarDate(date) || startMinutes === null || endMinutes === null || endMinutes <= startMinutes) {
    return null;
  }
  const start = toInstant(date, startMinutes);
  const end = toInstant(date, endMinutes);
  if (start === null || end === null) {
    return null;
  }
  return Math.round((end.getTime() - start.getTime()) / 60000);
}

/**
 * The detailed view sends the same request as quick entry, plus the priority and the
 * work description when they differ from the backend defaults. Planned stops have no
 * backend storage, so they are never part of the request.
 */
export function buildDetailedVisit(
  draft: VisitDraft,
  extras: PlanExtras,
  services: ServiceOption[],
  now: Date,
): BuildResult {
  const result = buildPlannedVisit(draft, services, now);
  const errors: VisitErrors = { ...result.errors };

  let priority = NORMAL_PRIORITY;
  for (const choice of PRIORITY_CHOICES) {
    if (choice.value === extras.priority) {
      priority = choice.value;
    }
  }

  if (hasNullCharacter(extras.description)) {
    errors.description = 'Työn kuvauksessa on merkki, jota ei voi tallentaa.';
  } else if (isTextTooLong(extras.description)) {
    errors.description = 'Työn kuvaus on liian pitkä.';
  }

  if (!result.request || errors.description) {
    return { errors, request: null };
  }

  const request: PlannedVisitRequest = { ...result.request };
  if (priority !== NORMAL_PRIORITY) {
    request.priority = priority;
  }
  if (extras.description.trim()) {
    request.description = extras.description;
  }
  return { errors, request };
}
