// Synthetic data for the development preview only. Never part of a production build.
// The clients and services below are the one preview source of the client, service and visit views.
import type { ClientGateway } from '../features/clients/clientGateway';
import { clientAddress, clientName, defaultServiceId } from '../features/clients/clientRules';
import type { ServiceGateway } from '../features/services/serviceGateway';
import type { VisitCalendarGateway } from '../features/calendar/calendarGateway';
import { weekStartOf } from '../features/calendar/calendarDates';
import { canComplete } from '../features/calendar/calendarRules';
import { toPlannedSummary } from '../features/visits/calendarPrefill';
import type { RouteClient, RouteGateway } from '../features/routes/routeGateway';
import type { ErrandSearchProvider, PlaceBook, VisitGateway } from '../features/visits/visitGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { centsToDecimal, decimalInCents } from '../features/visits/visitRules';
import type { ClientCreateRequest, ClientRecord, ClientUpdateRequest } from '../types/client';
import type { ServiceCreateRequest, ServiceRecord, ServiceUpdateRequest } from '../types/service';
import type {
  ClientOption,
  ErrandPlace,
  PlannedRoute,
  PlannedVisitRequest,
  PlannedVisitSummary,
  SavedPlace,
  SavedRoute,
  SavedRouteLeg,
  ServiceOption,
} from '../types/visit';
import type { CalendarName, VisitRange, VisitRecord, VisitRecordChanges, VisitStatus } from '../types/visitRecord';
import { addDays, dateInVisitZone, toInstant } from '../features/visits/visitTime';

// Synthetic clients and services. Changes made in the preview are kept in memory only, for as
// long as the page is open; nothing is written to the browser storage.
const clientRecords: ClientRecord[] = [
  {
    id: 1,
    firstName: 'Esimerkkiasiakas',
    lastName: '1',
    phone: '040 000 0001',
    email: null,
    streetAddress: 'Esimerkkikatu 1',
    postalCode: '00100',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [1, 3],
  },
  {
    id: 2,
    firstName: 'Esimerkkiasiakas',
    lastName: '2',
    phone: '040 000 0002',
    email: 'asiakas2@example.com',
    streetAddress: 'Kauppakuja 7',
    postalCode: '00200',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [2],
  },
  {
    id: 3,
    firstName: 'Esimerkkiasiakas',
    lastName: '3',
    phone: null,
    email: null,
    streetAddress: 'Puistotie 3',
    postalCode: '00300',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [1],
  },
  {
    id: 4,
    firstName: 'Arkistoitu',
    lastName: 'esimerkkiasiakas',
    phone: null,
    email: null,
    streetAddress: null,
    postalCode: null,
    city: null,
    archived: true,
    serviceIds: [],
  },
  {
    id: 5,
    firstName: 'Pena',
    lastName: 'Esimerkki',
    phone: '040 000 0005',
    email: null,
    streetAddress: 'Lehtokuja 2',
    postalCode: '00500',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [5, 6, 7],
  },
  {
    id: 6,
    firstName: 'Hilma',
    lastName: 'Esimerkki',
    phone: '040 000 0006',
    email: null,
    streetAddress: 'Rantatie 5',
    postalCode: '00600',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [6, 7, 5],
  },
  {
    id: 7,
    firstName: 'Aino',
    lastName: 'Esimerkki',
    phone: null,
    email: null,
    streetAddress: 'Mäntypolku 9',
    postalCode: '00700',
    city: 'Esimerkkilä',
    archived: false,
    serviceIds: [7, 1],
  },
];

const serviceRecords: ServiceRecord[] = [
  {
    id: 1,
    name: 'Asiakaskäynti',
    description: 'Käynti asiakkaan luona sovitun mukaisesti.',
    defaultHourlyRate: '32.00',
    archived: false,
    defaultDurationMinutes: 45,
  },
  {
    id: 2,
    name: 'Asennustyö',
    description: 'Laitteiden ja tarvikkeiden asennus.',
    defaultHourlyRate: '45.50',
    archived: false,
    defaultDurationMinutes: 90,
  },
  {
    id: 3,
    name: 'Konsultointi',
    description: null,
    defaultHourlyRate: null,
    archived: false,
  },
  {
    id: 4,
    name: 'Ylläpitotyö',
    description: 'Säännöllinen ylläpito.',
    defaultHourlyRate: '28.00',
    archived: true,
  },
  {
    id: 5,
    name: 'Kaupassa käynti',
    description: 'Ostokset asiakkaan kanssa tai puolesta.',
    defaultHourlyRate: '34.00',
    archived: false,
    defaultDurationMinutes: 60,
  },
  {
    id: 6,
    name: 'Pankkiasiointi',
    description: 'Asiointi pankissa asiakkaan kanssa.',
    defaultHourlyRate: '36.00',
    archived: false,
    defaultDurationMinutes: 45,
  },
  {
    id: 7,
    name: 'Siivous',
    description: 'Kodin siivous.',
    defaultHourlyRate: '30.00',
    archived: false,
    defaultDurationMinutes: 120,
  },
];

let nextClientId = 100;
let nextServiceId = 100;

function copyClient(record: ClientRecord): ClientRecord {
  return { ...record, serviceIds: [...record.serviceIds] };
}

function findClientRecord(clientId: number): ClientRecord {
  for (const record of clientRecords) {
    if (record.id === clientId) {
      return record;
    }
  }
  throw new Error('Client not found');
}

function findServiceRecord(serviceId: number): ServiceRecord {
  for (const record of serviceRecords) {
    if (record.id === serviceId) {
      return record;
    }
  }
  throw new Error('Service not found');
}

/** The active clients as the visit views list them. Archived ones are not offered. */
function activeClientOptions(): ClientOption[] {
  const options: ClientOption[] = [];
  for (const record of clientRecords) {
    if (record.archived) {
      continue;
    }
    const option: ClientOption = { id: record.id, name: clientName(record) };
    const serviceId = defaultServiceId(record, serviceRecords);
    if (serviceId !== undefined) {
      option.defaultServiceId = serviceId;
    }
    // The address is the area of an errand search; the name is never part of it.
    const area = clientAddress(record);
    if (area) {
      option.travel = { area };
    }
    options.push(option);
  }
  return options;
}

/** The active services as the visit views list them; the hourly price is the default price. */
function activeServiceOptions(): ServiceOption[] {
  const options: ServiceOption[] = [];
  for (const record of serviceRecords) {
    if (record.archived) {
      continue;
    }
    const option: ServiceOption = {
      id: record.id,
      name: record.name,
      defaultHourlyRate: record.defaultHourlyRate,
    };
    if (record.defaultDurationMinutes !== undefined) {
      option.defaultDurationMinutes = record.defaultDurationMinutes;
    }
    options.push(option);
  }
  return options;
}

/** Clients by name for the calendar and the search: the archived ones too, so their history is found. */
function allClientNames(): CalendarName[] {
  const names: CalendarName[] = [];
  for (const record of clientRecords) {
    names.push({ id: record.id, name: clientName(record), archived: record.archived });
  }
  return names;
}

function allServiceNames(): CalendarName[] {
  const names: CalendarName[] = [];
  for (const record of serviceRecords) {
    names.push({ id: record.id, name: record.name, archived: record.archived });
  }
  return names;
}

// The one in-memory visit store of the preview. The calendar, the search and the visit forms all
// read and change it, so a change in one view shows in the others at once. It is filled on first
// use, never when the module loads, and nothing is written to the browser storage.
const visitRecords: VisitRecord[] = [];
let visitsSeeded = false;
let nextVisitId = 1000;

interface SeedVisit {
  id: number;
  clientId: number;
  serviceId: number;
  status: VisitStatus;
  /** The local day of the visit, or null for a visit planned only for a week. */
  date: string | null;
  /** Minutes after local midnight, or null when no time is known. */
  start: number | null;
  minutes: number | null;
  price: string | null;
  distanceKm?: string | null;
  expensesCents?: number | null;
  plannedWeek?: string | null;
}

function instantText(date: string | null, minutes: number | null): string | null {
  if (date === null || minutes === null) {
    return null;
  }
  const instant = toInstant(date, minutes);
  if (!instant) {
    return null;
  }
  return instant.toISOString();
}

function addMinutes(instant: string | null, minutes: number | null): string | null {
  if (instant === null || minutes === null) {
    return null;
  }
  return new Date(new Date(instant).getTime() + minutes * 60000).toISOString();
}

/** A visit record from the short seed form. A completed visit has its actual times only. */
function seedRecord(seed: SeedVisit): VisitRecord {
  const start = instantText(seed.date, seed.start);
  const record: VisitRecord = {
    id: seed.id,
    clientId: seed.clientId,
    serviceId: seed.serviceId,
    status: seed.status,
    plannedWeek: null,
    plannedDate: seed.date,
    plannedAt: start,
    plannedDurationMinutes: seed.minutes,
    startedAt: null,
    endedAt: null,
    price: seed.price,
    distanceKm: null,
    expensesCents: 0,
    priority: 2,
    description: null,
    note: null,
  };
  if (seed.date !== null) {
    record.plannedWeek = weekStartOf(seed.date);
  }
  if (seed.plannedWeek !== undefined) {
    record.plannedWeek = seed.plannedWeek;
  }
  if (seed.status === 'completed') {
    record.startedAt = start;
    record.endedAt = addMinutes(start, seed.minutes);
    if (seed.distanceKm !== undefined) {
      record.distanceKm = seed.distanceKm;
    }
  }
  if (seed.expensesCents !== undefined) {
    record.expensesCents = seed.expensesCents;
  }
  return record;
}

const C = 'completed';
const P = 'planned';
const X = 'cancelled';

/**
 * Fixed historical visits of 2025–2026. June 2026 has six completed Pankkiasiointi visits (Pena 3,
 * Hilma 2, Aino 1), one cancelled and one planned; visit 219 started on 30 June in UTC but on
 * 1 July in Helsinki, so it belongs to July. Week 53 of 2026 (28.12.2026–3.1.2027) crosses both a
 * month and a year. Fixed planned visits use only the new example services, so the list of the
 * completion view never gets a second visit of the services the other views pick by name.
 */
const fixedVisitSeeds: SeedVisit[] = [
  { id: 201, clientId: 6, serviceId: 7, status: C, date: '2025-03-12', start: 600, minutes: 120, price: '30.00', distanceKm: '8.40' },
  { id: 202, clientId: 7, serviceId: 7, status: C, date: '2025-09-05', start: 540, minutes: 120, price: '30.00', distanceKm: '6.20' },
  { id: 203, clientId: 5, serviceId: 7, status: C, date: '2025-11-20', start: 720, minutes: 90, price: '30.00', distanceKm: '10.00', expensesCents: null },
  { id: 204, clientId: 5, serviceId: 7, status: C, date: '2026-01-15', start: 600, minutes: 120, price: '30.00', distanceKm: '10.00' },
  { id: 205, clientId: 6, serviceId: 7, status: C, date: '2026-02-10', start: 540, minutes: 120, price: '30.00', distanceKm: '8.40' },
  { id: 206, clientId: 7, serviceId: 7, status: C, date: '2026-04-22', start: 780, minutes: 120, price: '30.00', distanceKm: '6.20', expensesCents: 350 },
  { id: 207, clientId: 5, serviceId: 7, status: X, date: '2026-05-06', start: 600, minutes: 120, price: '30.00' },
  { id: 208, clientId: 5, serviceId: 7, status: C, date: '2026-06-17', start: 600, minutes: 120, price: '30.00', distanceKm: '10.00' },
  { id: 209, clientId: 6, serviceId: 7, status: C, date: '2026-08-26', start: 540, minutes: 120, price: '30.00', distanceKm: '8.40' },
  { id: 210, clientId: 7, serviceId: 7, status: C, date: '2026-10-07', start: 720, minutes: 120, price: '30.00', distanceKm: '6.20' },
  { id: 211, clientId: 5, serviceId: 6, status: C, date: '2026-06-02', start: 600, minutes: 45, price: '36.00', distanceKm: '4.20' },
  { id: 212, clientId: 6, serviceId: 6, status: C, date: '2026-06-04', start: 660, minutes: 45, price: '36.00', distanceKm: '3.80' },
  { id: 213, clientId: 5, serviceId: 6, status: C, date: '2026-06-09', start: 600, minutes: 45, price: '36.00', distanceKm: '4.20' },
  { id: 214, clientId: 7, serviceId: 6, status: C, date: '2026-06-11', start: 780, minutes: 45, price: '36.00', distanceKm: '5.00' },
  { id: 215, clientId: 6, serviceId: 6, status: C, date: '2026-06-18', start: 660, minutes: 45, price: '36.00', distanceKm: '3.80' },
  { id: 216, clientId: 5, serviceId: 6, status: C, date: '2026-06-23', start: 840, minutes: 45, price: '36.00', distanceKm: '4.20' },
  { id: 217, clientId: 7, serviceId: 6, status: X, date: '2026-06-25', start: 600, minutes: 45, price: '36.00' },
  { id: 218, clientId: 6, serviceId: 6, status: P, date: '2026-06-30', start: 660, minutes: 45, price: '36.00' },
  { id: 219, clientId: 5, serviceId: 6, status: C, date: '2026-07-01', start: 30, minutes: 45, price: '36.00', distanceKm: '4.20' },
  { id: 220, clientId: 5, serviceId: 5, status: C, date: '2026-03-04', start: 600, minutes: 60, price: '34.00', distanceKm: '6.00' },
  { id: 221, clientId: 5, serviceId: 5, status: C, date: '2026-09-16', start: 600, minutes: 60, price: '34.00', distanceKm: '6.00', expensesCents: 250 },
  { id: 222, clientId: 5, serviceId: 5, status: P, date: '2027-01-13', start: 600, minutes: 60, price: '34.00' },
  { id: 223, clientId: 4, serviceId: 1, status: C, date: '2025-12-03', start: 540, minutes: 45, price: '32.00', distanceKm: '3.00' },
  { id: 224, clientId: 4, serviceId: 1, status: C, date: '2026-02-18', start: 540, minutes: 45, price: '32.00', distanceKm: '3.00' },
  { id: 225, clientId: 1, serviceId: 4, status: C, date: '2026-03-25', start: 780, minutes: 60, price: '28.00', distanceKm: '5.20' },
  { id: 226, clientId: 2, serviceId: 4, status: C, date: '2026-05-13', start: 780, minutes: 90, price: '28.00', distanceKm: '8.10' },
  { id: 227, clientId: 1, serviceId: 3, status: C, date: '2026-04-08', start: 600, minutes: 60, price: null },
  { id: 228, clientId: 7, serviceId: 1, status: C, date: '2026-11-30', start: 600, minutes: 45, price: '32.00', distanceKm: '6.20' },
  { id: 229, clientId: 6, serviceId: 5, status: C, date: '2026-12-04', start: 720, minutes: 60, price: '34.00', distanceKm: '3.00' },
  { id: 230, clientId: 7, serviceId: 7, status: P, date: '2026-12-30', start: 540, minutes: 120, price: '30.00' },
  { id: 231, clientId: 5, serviceId: 5, status: P, date: '2026-12-31', start: 600, minutes: 60, price: '34.00' },
  { id: 232, clientId: 6, serviceId: 6, status: P, date: '2027-01-02', start: 660, minutes: 45, price: '36.00' },
  { id: 233, clientId: 3, serviceId: 6, status: P, date: null, start: null, minutes: null, price: '36.00', plannedWeek: '2026-12-28' },
  { id: 234, clientId: 7, serviceId: 5, status: P, date: '2027-01-04', start: 600, minutes: 60, price: '34.00' },
];

/**
 * Visits placed relative to today, so the calendar of the current weeks is never empty: past
 * completed visits, the planned visits of yesterday and two days ago that were not completed, a
 * visit planned only for this week, and a day with seven visits.
 */
function relativeVisitSeeds(today: string): SeedVisit[] {
  const busyDay = addDays(today, 2);
  return [
    { id: 301, clientId: 5, serviceId: 5, status: C, date: addDays(today, -14), start: 600, minutes: 60, price: '34.00', distanceKm: '6.00' },
    { id: 302, clientId: 5, serviceId: 5, status: C, date: addDays(today, -7), start: 600, minutes: 60, price: '34.00', distanceKm: '6.00' },
    { id: 303, clientId: 6, serviceId: 1, status: C, date: addDays(today, -6), start: 540, minutes: 45, price: '32.00', distanceKm: '3.10' },
    { id: 304, clientId: 7, serviceId: 1, status: C, date: today, start: 480, minutes: 60, price: '32.00', distanceKm: '6.20' },
    { id: 305, clientId: 5, serviceId: 5, status: P, date: addDays(today, 1), start: 600, minutes: 60, price: '34.00' },
    { id: 306, clientId: 1, serviceId: 1, status: P, date: busyDay, start: 480, minutes: 45, price: '32.00' },
    { id: 307, clientId: 2, serviceId: 2, status: P, date: busyDay, start: 540, minutes: 90, price: '45.50' },
    { id: 308, clientId: 6, serviceId: 6, status: P, date: busyDay, start: 660, minutes: 45, price: '36.00' },
    { id: 309, clientId: 7, serviceId: 5, status: P, date: busyDay, start: 750, minutes: 60, price: '34.00' },
    { id: 310, clientId: 3, serviceId: 1, status: P, date: busyDay, start: 840, minutes: 45, price: '32.00' },
    { id: 311, clientId: 5, serviceId: 6, status: P, date: busyDay, start: 930, minutes: 45, price: '36.00' },
    { id: 312, clientId: 6, serviceId: 5, status: P, date: busyDay, start: 1020, minutes: 60, price: '34.00' },
    { id: 313, clientId: 2, serviceId: 2, status: X, date: addDays(today, 3), start: 600, minutes: 90, price: '45.50' },
    { id: 314, clientId: 5, serviceId: 5, status: P, date: addDays(today, 8), start: 600, minutes: 60, price: '34.00' },
    { id: 315, clientId: 7, serviceId: 1, status: P, date: addDays(today, 9), start: 540, minutes: 45, price: '32.00' },
    { id: 316, clientId: 6, serviceId: 5, status: P, date: addDays(today, 15), start: 720, minutes: 60, price: '34.00' },
  ];
}

/** The planned visits the completion view has always offered: 101–103, unchanged. */
function examplePlannedRecords(today: string): VisitRecord[] {
  const yesterday = addDays(today, -1);
  const twoDaysAgo = addDays(today, -2);
  const visit101 = seedRecord({ id: 101, clientId: 1, serviceId: 1, status: P, date: yesterday, start: 840, minutes: 60, price: '32.00' });
  visit101.plannedWeek = null;
  const visit102 = seedRecord({ id: 102, clientId: 2, serviceId: 2, status: P, date: twoDaysAgo, start: null, minutes: null, price: '45.50' });
  visit102.plannedWeek = null;
  const visit103 = seedRecord({
    id: 103,
    clientId: 1,
    serviceId: 3,
    status: P,
    date: null,
    start: null,
    minutes: null,
    price: null,
    plannedWeek: weekStartOf(today),
  });
  return [visit101, visit102, visit103];
}

function visitStore(): VisitRecord[] {
  if (!visitsSeeded) {
    visitsSeeded = true;
    const today = dateInVisitZone(new Date());
    for (const record of examplePlannedRecords(today)) {
      visitRecords.push(record);
    }
    for (const seed of fixedVisitSeeds) {
      visitRecords.push(seedRecord(seed));
    }
    for (const seed of relativeVisitSeeds(today)) {
      visitRecords.push(seedRecord(seed));
    }
  }
  return visitRecords;
}

function findVisitRecord(visitId: number): VisitRecord {
  for (const record of visitStore()) {
    if (record.id === visitId) {
      return record;
    }
  }
  throw new VisitGatewayError('not-found');
}

/** The sum of the legs as a decimal string, or null when a leg has no known length. */
function tripDistance(legs: { distance_km: string | null }[]): string | null {
  let total = 0;
  for (const leg of legs) {
    if (leg.distance_km === null) {
      return null;
    }
    const hundredths = decimalInCents(leg.distance_km);
    if (hundredths === null) {
      return null;
    }
    total += hundredths;
  }
  return centsToDecimal(total);
}

// Synthetic routes between the example places below. The home visit of each client comes
// first and is the default; the way out and the way back differ on purpose. The route
// register, the visit views and the client details all read and change these same lists.
const clientRoutes: SavedRoute[] = [
  {
    id: 'client-1',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 1,
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 1', distanceKm: '5.20', minutes: 9 },
      { from: 'Esimerkkiasiakas 1', to: 'Koti', distanceKm: '5.40', minutes: 10 },
    ],
  },
  {
    id: 'client-2',
    kind: 'client',
    name: 'Hilman lähikauppa',
    isDefault: false,
    clientId: 1,
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 1', distanceKm: '5.20', minutes: 9 },
      { from: 'Esimerkkiasiakas 1', to: 'Hilman lähikauppa', distanceKm: '1.40', minutes: 4 },
      { from: 'Hilman lähikauppa', to: 'Esimerkkiasiakas 1', distanceKm: '1.60', minutes: 4 },
      { from: 'Esimerkkiasiakas 1', to: 'Koti', distanceKm: '5.40', minutes: 10 },
    ],
  },
  {
    id: 'client-3',
    kind: 'client',
    name: 'Hilman apteekkikäynti',
    isDefault: false,
    clientId: 1,
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 1', distanceKm: '5.20', minutes: 9 },
      { from: 'Esimerkkiasiakas 1', to: 'Hilman apteekki', distanceKm: '3.10', minutes: 6 },
      { from: 'Hilman apteekki', to: 'Esimerkkiasiakas 1', distanceKm: '3.40', minutes: 7 },
      { from: 'Esimerkkiasiakas 1', to: 'Koti', distanceKm: '5.40', minutes: 10 },
    ],
  },
  {
    id: 'client-4',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 2,
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 2', distanceKm: '8.10', minutes: 12 },
      { from: 'Esimerkkiasiakas 2', to: 'Koti', distanceKm: '8.30', minutes: 12 },
    ],
  },
  {
    id: 'client-5',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 6,
    legs: [
      { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50', minutes: 8 },
      { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60', minutes: 8 },
    ],
  },
  {
    id: 'client-6',
    kind: 'client',
    name: 'Hilman lähikauppa',
    isDefault: false,
    clientId: 6,
    legs: [
      { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50', minutes: 8 },
      { from: 'Hilma Esimerkki', to: 'Hilman lähikauppa', distanceKm: '2.10', minutes: 4 },
      { from: 'Hilman lähikauppa', to: 'Hilma Esimerkki', distanceKm: '2.30', minutes: 5 },
      { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60', minutes: 8 },
    ],
  },
  {
    id: 'client-7',
    kind: 'client',
    name: 'Hilman apteekkikäynti',
    isDefault: false,
    clientId: 6,
    legs: [
      { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50', minutes: 8 },
      { from: 'Hilma Esimerkki', to: 'Hilman apteekki', distanceKm: '2.40', minutes: 5 },
      { from: 'Hilman apteekki', to: 'Hilma Esimerkki', distanceKm: '2.40', minutes: 5 },
      { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60', minutes: 8 },
    ],
  },
  {
    id: 'client-8',
    kind: 'client',
    name: 'Hilman pankkiasiointi',
    isDefault: false,
    clientId: 6,
    legs: [
      { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50', minutes: 8 },
      { from: 'Hilma Esimerkki', to: 'Hilman pankki', distanceKm: '1.40', minutes: 3 },
      { from: 'Hilman pankki', to: 'Hilma Esimerkki', distanceKm: '1.50', minutes: 3 },
      { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60', minutes: 8 },
    ],
  },
  {
    id: 'client-9',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 3,
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 3', distanceKm: '5.00', minutes: 9 },
      { from: 'Esimerkkiasiakas 3', to: 'Koti', distanceKm: '5.10', minutes: 9 },
    ],
  },
  {
    id: 'client-10',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 5,
    legs: [
      { from: 'Koti', to: 'Pena Esimerkki', distanceKm: '4.00', minutes: 7 },
      { from: 'Pena Esimerkki', to: 'Koti', distanceKm: '4.10', minutes: 7 },
    ],
  },
  {
    id: 'client-11',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
    clientId: 7,
    legs: [
      { from: 'Koti', to: 'Aino Esimerkki', distanceKm: '3.10', minutes: 6 },
      { from: 'Aino Esimerkki', to: 'Koti', distanceKm: '3.20', minutes: 6 },
    ],
  },
];

const ownRoutes: SavedRoute[] = [
  {
    id: 'own-1',
    kind: 'own',
    name: 'Aamukierros',
    isDefault: false,
    clientIds: [1, 2],
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 1', distanceKm: '5.20', minutes: 9 },
      { from: 'Esimerkkiasiakas 1', to: 'Esimerkkiasiakas 2', distanceKm: '9.70', minutes: 15 },
      { from: 'Esimerkkiasiakas 2', to: 'Koti', distanceKm: '8.30', minutes: 12 },
    ],
  },
  {
    id: 'own-2',
    kind: 'own',
    name: 'Toimistokäynti',
    isDefault: false,
    clientIds: [],
    legs: [
      { from: 'Koti', to: 'Toimisto', distanceKm: '12.00', minutes: 18 },
      { from: 'Toimisto', to: 'Koti', distanceKm: '12.50', minutes: 19 },
    ],
  },
  {
    id: 'own-3',
    kind: 'own',
    name: 'Koti–Pankki',
    isDefault: false,
    clientIds: [],
    legs: [
      { from: 'Koti', to: 'Pankki', distanceKm: '4.20', minutes: 7 },
      { from: 'Pankki', to: 'Koti', distanceKm: '4.40', minutes: 8 },
    ],
  },
  {
    id: 'own-4',
    kind: 'own',
    name: 'Koti–Toimisto',
    isDefault: false,
    clientIds: [],
    legs: [
      { from: 'Koti', to: 'Toimisto', distanceKm: '12.00', minutes: 18 },
      { from: 'Toimisto', to: 'Koti', distanceKm: '12.00', minutes: 18 },
    ],
  },
  {
    id: 'own-5',
    kind: 'own',
    name: 'Tarvikkeiden hankinta',
    isDefault: false,
    clientIds: [],
    legs: [
      { from: 'Koti', to: 'Tarvikeliike', distanceKm: '7.30', minutes: 12 },
      { from: 'Tarvikeliike', to: 'Posti', distanceKm: '6.70', minutes: 11 },
      { from: 'Posti', to: 'Koti', distanceKm: '3.90', minutes: 7 },
    ],
  },
  {
    id: 'own-6',
    kind: 'own',
    name: 'Koti–Posti',
    isDefault: false,
    clientIds: [],
    legs: [
      { from: 'Koti', to: 'Posti', distanceKm: '3.90', minutes: 7 },
      { from: 'Posti', to: 'Koti', distanceKm: '4.10', minutes: 7 },
    ],
  },
];

// The example results of the place search; the search behind them is not a map service.
const errandPlaces: ErrandPlace[] = [
  { id: 'place-1', name: 'Esimerkkiapteekki', address: 'Esimerkkikatu 5, Esimerkkilä' },
  { id: 'place-2', name: 'S-market Esimerkkilä', address: 'Kauppakuja 1, Esimerkkilä' },
  { id: 'place-3', name: 'Esimerkkikirjasto', address: 'Kirjastonkatu 3, Esimerkkilä' },
  { id: 'place-4', name: 'Esimerkkiposti', address: 'Postitie 8, Esimerkkilä' },
  { id: 'place-5', name: 'Esimerkkipankki', address: 'Pankkikatu 2, Esimerkkilä' },
  { id: 'place-6', name: 'Esimerkkitoimisto', address: 'Toimistotie 10, Esimerkkilä' },
  { id: 'place-7', name: 'Esimerkkirauta', address: 'Rautakuja 4, Esimerkkilä' },
];

interface ExamplePosition {
  x: number;
  y: number;
}

// Example positions in kilometres, from which the example distances are counted. They are
// not real places and no map service is used.
const examplePositions: Record<string, ExamplePosition> = {
  Koti: { x: 0, y: 0 },
  'Esimerkkiasiakas 1': { x: 5.2, y: 0 },
  'Esimerkkiasiakas 2': { x: 0, y: -8.2 },
  'Esimerkkiasiakas 3': { x: -3, y: 4 },
  'Pena Esimerkki': { x: 2.4, y: -3.2 },
  'Hilma Esimerkki': { x: 3.6, y: 2.7 },
  'Aino Esimerkki': { x: 0, y: 3.1 },
  Toimisto: { x: -12, y: 0 },
  'place-1': { x: 6, y: 3 },
  'place-2': { x: 5.2, y: 1.4 },
  'place-3': { x: 7.5, y: 1 },
  'place-4': { x: 3.5, y: 1.8 },
  'place-5': { x: 4.2, y: 4 },
  'place-6': { x: -12, y: 0 },
  'place-7': { x: 6.8, y: -2.7 },
};

/** A saved errand place with the example position it was found at, if any. */
interface StoredPlace extends SavedPlace {
  position: ExamplePosition | null;
}

// The saved errand places, each under the user's own name. The first two are the places the
// visit views have always offered.
const savedPlaces: StoredPlace[] = [
  {
    id: 'saved-1',
    alias: 'Hilman lähikauppa',
    officialName: 'S-market Esimerkkilä',
    address: 'Kauppakuja 1, Esimerkkilä',
    clientId: 6,
    position: examplePositions['place-2'],
  },
  {
    id: 'saved-2',
    alias: 'Hilman apteekki',
    officialName: 'Esimerkkiapteekki',
    address: 'Esimerkkikatu 5, Esimerkkilä',
    clientId: 6,
    position: examplePositions['place-1'],
  },
  {
    id: 'saved-3',
    alias: 'Hilman pankki',
    officialName: 'Esimerkkipankki',
    address: 'Pankkikatu 2, Esimerkkilä',
    clientId: 6,
    position: examplePositions['place-5'],
  },
  {
    id: 'saved-4',
    alias: 'Pankki',
    officialName: 'Esimerkkipankki',
    address: 'Pankkikatu 2, Esimerkkilä',
    clientId: null,
    position: examplePositions['place-5'],
  },
  {
    id: 'saved-5',
    alias: 'Toimisto',
    officialName: 'Esimerkkitoimisto',
    address: 'Toimistotie 10, Esimerkkilä',
    clientId: null,
    position: examplePositions['place-6'],
  },
  {
    id: 'saved-6',
    alias: 'Posti',
    officialName: 'Esimerkkiposti',
    address: 'Postitie 8, Esimerkkilä',
    clientId: null,
    position: examplePositions['place-4'],
  },
  {
    id: 'saved-7',
    alias: 'Tarvikeliike',
    officialName: 'Esimerkkirauta',
    address: 'Rautakuja 4, Esimerkkilä',
    clientId: null,
    position: examplePositions['place-7'],
  },
];

let nextRouteNumber = 100;
let nextPlaceNumber = 100;

function examplePosition(name: string): ExamplePosition | null {
  if (examplePositions[name]) {
    return examplePositions[name];
  }
  for (const place of savedPlaces) {
    if (place.alias === name) {
      return place.position;
    }
  }
  return null;
}

/** Example distances only: straight lines between the example positions, to 0,1 km. */
function exampleDistance(from: string, to: string): string | null {
  const start = examplePosition(from);
  const end = examplePosition(to);
  if (!start || !end) {
    return null;
  }
  const tenths = Math.round(Math.hypot(end.x - start.x, end.y - start.y) * 10);
  return `${Math.floor(tenths / 10)}.${tenths % 10}0`;
}

function positionOf(found: ErrandPlace | null): ExamplePosition | null {
  if (!found || !examplePositions[found.id]) {
    return null;
  }
  return examplePositions[found.id];
}

const previewPlaces: PlaceBook = {
  isPreview: true,

  async loadPlaces() {
    const names: string[] = [];
    for (const place of savedPlaces) {
      names.push(place.alias);
    }
    return names;
  },

  async addPlace(found, name) {
    nextPlaceNumber += 1;
    savedPlaces.push({
      id: `saved-${nextPlaceNumber}`,
      alias: name,
      officialName: found.name,
      address: found.address,
      clientId: null,
      position: positionOf(found),
    });
  },

  distanceKm(from, to) {
    return exampleDistance(from, to);
  },
};

/** Example results only: the text is matched against the example places, the area is not used. */
const previewErrandSearch: ErrandSearchProvider = {
  isPreview: true,

  async search(query) {
    const text = query.text.trim().toLocaleLowerCase('fi-FI');
    const found: ErrandPlace[] = [];
    if (!text) {
      return found;
    }
    for (const place of errandPlaces) {
      const haystack = `${place.name} ${place.address}`.toLocaleLowerCase('fi-FI');
      if (haystack.includes(text)) {
        found.push({ ...place });
      }
    }
    return found;
  },
};

function copyLegs(legs: SavedRouteLeg[]): SavedRouteLeg[] {
  const copies: SavedRouteLeg[] = [];
  for (const leg of legs) {
    copies.push({ ...leg });
  }
  return copies;
}

function copyRoute(route: SavedRoute): SavedRoute {
  const copy: SavedRoute = { ...route, legs: copyLegs(route.legs) };
  if (route.clientIds) {
    copy.clientIds = [...route.clientIds];
  }
  return copy;
}

function copyRoutes(routes: SavedRoute[]): SavedRoute[] {
  const copies: SavedRoute[] = [];
  for (const route of routes) {
    copies.push(copyRoute(route));
  }
  return copies;
}

function copyPlace(place: StoredPlace): SavedPlace {
  return {
    id: place.id,
    alias: place.alias,
    officialName: place.officialName,
    address: place.address,
    clientId: place.clientId,
  };
}

function hasHomeRoute(clientId: number): boolean {
  for (const route of clientRoutes) {
    if (route.clientId === clientId && route.isDefault) {
      return true;
    }
  }
  return false;
}

/**
 * Every active client has its home visit (Koti → asiakas → Koti), also a client added later.
 * It is never removed or renamed, so it stays the first and default route of the visit views.
 */
function ensureHomeRoutes() {
  for (const record of clientRecords) {
    if (record.archived || hasHomeRoute(record.id)) {
      continue;
    }
    const name = clientName(record);
    nextRouteNumber += 1;
    clientRoutes.push({
      id: `client-${nextRouteNumber}`,
      kind: 'client',
      name: 'Kotikäynti',
      isDefault: true,
      clientId: record.id,
      legs: [
        { from: 'Koti', to: name, distanceKm: exampleDistance('Koti', name) },
        { from: name, to: 'Koti', distanceKm: exampleDistance(name, 'Koti') },
      ],
    });
  }
}

/** The routes of one client, the home visit included. */
function routesOfClient(clientId: number): SavedRoute[] {
  ensureHomeRoutes();
  const routes: SavedRoute[] = [];
  for (const route of clientRoutes) {
    if (route.clientId === clientId) {
      routes.push(route);
    }
  }
  return routes;
}

/** The active clients whose names an own route passes, so that their details list it. */
function clientsOnLegs(legs: SavedRouteLeg[]): number[] {
  const ids: number[] = [];
  for (const record of clientRecords) {
    if (record.archived) {
      continue;
    }
    const name = clientName(record);
    for (const leg of legs) {
      if ((leg.from === name || leg.to === name) && !ids.includes(record.id)) {
        ids.push(record.id);
      }
    }
  }
  return ids;
}

function findStoredRoute(routeId: string): SavedRoute {
  for (const route of clientRoutes) {
    if (route.id === routeId) {
      return route;
    }
  }
  for (const route of ownRoutes) {
    if (route.id === routeId) {
      return route;
    }
  }
  throw new VisitGatewayError('not-found');
}

function findStoredPlace(placeId: string): StoredPlace {
  for (const place of savedPlaces) {
    if (place.id === placeId) {
      return place;
    }
  }
  throw new VisitGatewayError('not-found');
}

function checkActiveClient(clientId: number | null): number {
  if (clientId === null) {
    throw new VisitGatewayError('invalid');
  }
  const record = findClientRecord(clientId);
  if (record.archived) {
    throw new VisitGatewayError('invalid');
  }
  return record.id;
}

function checkPlaceClient(clientId: number | null): number | null {
  if (clientId === null) {
    return null;
  }
  return checkActiveClient(clientId);
}

/**
 * The home visit keeps its name, client and places; only the kilometres of its legs change.
 * The legs are matched by position, so the way out and the way back stay separate.
 */
function homeRouteLegs(route: SavedRoute, legs: SavedRouteLeg[]): SavedRouteLeg[] {
  const updated: SavedRouteLeg[] = [];
  for (let index = 0; index < route.legs.length; index += 1) {
    const leg = { ...route.legs[index] };
    if (index < legs.length) {
      leg.distanceKm = legs[index].distanceKm;
    }
    updated.push(leg);
  }
  return updated;
}

/**
 * The preview route register: the same lists the visit views and the client details read.
 * Nothing is written to the browser storage. A saved trip of a visit is a copy of its own,
 * so editing or deleting a route or a place never changes it.
 */
export const previewRouteGateway: RouteGateway = {
  isPreview: true,
  errandSearch: previewErrandSearch,

  async load() {
    ensureHomeRoutes();
    const clients: RouteClient[] = [];
    const activeIds: number[] = [];
    for (const record of clientRecords) {
      if (!record.archived) {
        clients.push({ id: record.id, name: clientName(record) });
        activeIds.push(record.id);
      }
    }
    const routes: SavedRoute[] = [];
    for (const route of clientRoutes) {
      if (route.clientId !== undefined && activeIds.includes(route.clientId)) {
        routes.push(route);
      }
    }
    const places: SavedPlace[] = [];
    for (const place of savedPlaces) {
      places.push(copyPlace(place));
    }
    return { clients, clientRoutes: copyRoutes(routes), ownRoutes: copyRoutes(ownRoutes), places };
  },

  async createRoute(request) {
    nextRouteNumber += 1;
    if (request.kind === 'client') {
      const clientId = checkActiveClient(request.clientId);
      const id = `client-${nextRouteNumber}`;
      clientRoutes.push({
        id,
        kind: 'client',
        name: request.name,
        description: request.description,
        isDefault: false,
        clientId,
        legs: copyLegs(request.legs),
      });
      return { id };
    }
    const id = `own-${nextRouteNumber}`;
    ownRoutes.push({
      id,
      kind: 'own',
      name: request.name,
      description: request.description,
      isDefault: false,
      clientIds: clientsOnLegs(request.legs),
      legs: copyLegs(request.legs),
    });
    return { id };
  },

  async updateRoute(routeId, request) {
    const route = findStoredRoute(routeId);
    if (route.kind !== request.kind) {
      throw new VisitGatewayError('invalid');
    }
    if (route.isDefault) {
      route.legs = homeRouteLegs(route, request.legs);
      return;
    }
    route.name = request.name;
    route.description = request.description;
    route.legs = copyLegs(request.legs);
    if (route.kind === 'client') {
      route.clientId = checkActiveClient(request.clientId);
    } else {
      route.clientIds = clientsOnLegs(route.legs);
    }
  },

  async deleteRoute(routeId) {
    const route = findStoredRoute(routeId);
    if (route.isDefault) {
      throw new VisitGatewayError('invalid');
    }
    if (route.kind === 'client') {
      clientRoutes.splice(clientRoutes.indexOf(route), 1);
    } else {
      ownRoutes.splice(ownRoutes.indexOf(route), 1);
    }
  },

  async createPlace(request) {
    nextPlaceNumber += 1;
    const id = `saved-${nextPlaceNumber}`;
    savedPlaces.push({
      id,
      alias: request.alias,
      officialName: request.officialName,
      address: request.address,
      clientId: checkPlaceClient(request.clientId),
      position: positionOf(request.found),
    });
    return { id };
  },

  async updatePlace(placeId, request) {
    const place = findStoredPlace(placeId);
    place.alias = request.alias;
    place.officialName = request.officialName;
    place.address = request.address;
    place.clientId = checkPlaceClient(request.clientId);
    if (request.found) {
      place.position = positionOf(request.found);
    }
  },

  async deletePlace(placeId) {
    const place = findStoredPlace(placeId);
    savedPlaces.splice(savedPlaces.indexOf(place), 1);
  },

  distanceKm(from, to) {
    return exampleDistance(from, to);
  },
};

// The preview keeps the routes in memory only, for as long as the page is open.
const rememberedRoutes: { visitId: number; route: PlannedRoute }[] = [];

// The legs the planned visit of yesterday was planned with: a record of their own, so an edit
// of the saved route does not change the plan. A plain value keeps the store out of a
// production build.
const examplePlannedLegs: SavedRouteLeg[] = [
  { from: 'Koti', to: 'Esimerkkiasiakas 1', distanceKm: '5.20', minutes: 9 },
  { from: 'Esimerkkiasiakas 1', to: 'Hilman apteekki', distanceKm: '3.10', minutes: 6 },
  { from: 'Hilman apteekki', to: 'Esimerkkiasiakas 1', distanceKm: '3.40', minutes: 7 },
  { from: 'Esimerkkiasiakas 1', to: 'Koti', distanceKm: '5.40', minutes: 10 },
];

// The planned visit of yesterday was planned with a route other than the default one.
function examplePlannedRoute(visitId: number): PlannedRoute | null {
  if (visitId !== 101) {
    return null;
  }
  return { kind: 'client', routeId: 'client-3', name: 'Hilman apteekkikäynti', legs: copyLegs(examplePlannedLegs) };
}

function createdPlannedRecord(id: number, request: PlannedVisitRequest): VisitRecord {
  const record = seedRecord({
    id,
    clientId: request.client_id,
    serviceId: request.service_id,
    status: P,
    date: request.planned_date,
    start: null,
    minutes: null,
    price: null,
  });
  record.plannedAt = request.planned_at;
  if (request.planned_duration_minutes !== undefined) {
    record.plannedDurationMinutes = request.planned_duration_minutes;
  }
  if (request.price !== undefined) {
    record.price = request.price;
  }
  if (request.priority !== undefined) {
    record.priority = request.priority;
  }
  if (request.description !== undefined) {
    record.description = request.description;
  }
  if (request.note !== undefined) {
    record.note = request.note;
  }
  return record;
}

export const previewVisitGateway: VisitGateway = {
  isPreview: true,
  errandSearch: previewErrandSearch,
  places: previewPlaces,

  async loadOptions() {
    return { clients: activeClientOptions(), services: activeServiceOptions() };
  },

  async createPlannedVisit(request) {
    nextVisitId += 1;
    visitStore().push(createdPlannedRecord(nextVisitId, request));
    return { id: nextVisitId };
  },

  /**
   * The planned visits that can be completed now: their day or week has come. The backend lists
   * every planned visit; the preview leaves the future ones of its example calendar out.
   */
  async loadPlannedVisits() {
    const today = dateInVisitZone(new Date());
    const visits: PlannedVisitSummary[] = [];
    for (const record of visitStore()) {
      if (canComplete(record, today)) {
        visits.push(toPlannedSummary(record));
      }
    }
    return visits;
  },

  async completeVisit(visitId, request) {
    const record = findVisitRecord(visitId);
    record.status = 'completed';
    record.startedAt = request.started_at;
    record.endedAt = request.ended_at;
    if (request.note !== undefined) {
      record.note = request.note;
    }
  },

  async createCompletedVisit(request) {
    nextVisitId += 1;
    const record = seedRecord({
      id: nextVisitId,
      clientId: request.client_id,
      serviceId: request.service_id,
      status: C,
      date: null,
      start: null,
      minutes: null,
      price: null,
    });
    record.plannedWeek = null;
    record.startedAt = request.started_at;
    record.endedAt = request.ended_at;
    if (request.price !== undefined) {
      record.price = request.price;
    }
    if (request.note !== undefined) {
      record.note = request.note;
    }
    visitStore().push(record);
    return { id: nextVisitId };
  },

  async saveVisitTrip(visitId, request) {
    findVisitRecord(visitId).distanceKm = tripDistance(request.legs);
  },

  async loadClientRoutes(clientId) {
    return copyRoutes(routesOfClient(clientId));
  },

  async loadOwnRoutes() {
    return copyRoutes(ownRoutes);
  },

  async rememberPlannedRoute(visitId, route) {
    const legs = [];
    for (const leg of route.legs) {
      legs.push({ ...leg });
    }
    rememberedRoutes.push({ visitId, route: { ...route, legs } });
    return true;
  },

  async loadPlannedRoute(visitId) {
    let route = examplePlannedRoute(visitId);
    for (const remembered of rememberedRoutes) {
      if (remembered.visitId === visitId) {
        route = remembered.route;
      }
    }
    if (!route) {
      return null;
    }
    const legs = [];
    for (const leg of route.legs) {
      legs.push({ ...leg });
    }
    return { ...route, legs };
  },
};

/** The preview client data: the same records the visit views list. */
export const previewClientGateway: ClientGateway = {
  isPreview: true,

  async loadClients() {
    const clients: ClientRecord[] = [];
    for (const record of clientRecords) {
      clients.push(copyClient(record));
    }
    return clients;
  },

  async createClient(request: ClientCreateRequest) {
    nextClientId += 1;
    clientRecords.push({
      id: nextClientId,
      firstName: request.first_name,
      lastName: request.last_name,
      phone: request.phone,
      email: request.email,
      streetAddress: request.street_address,
      postalCode: request.postal_code,
      city: request.city,
      archived: false,
      serviceIds: [],
    });
    return { id: nextClientId };
  },

  async updateClient(clientId: number, changes: ClientUpdateRequest) {
    const record = findClientRecord(clientId);
    if (changes.first_name !== undefined) {
      record.firstName = changes.first_name;
    }
    if (changes.last_name !== undefined) {
      record.lastName = changes.last_name;
    }
    if (changes.phone !== undefined) {
      record.phone = changes.phone;
    }
    if (changes.email !== undefined) {
      record.email = changes.email;
    }
    if (changes.street_address !== undefined) {
      record.streetAddress = changes.street_address;
    }
    if (changes.postal_code !== undefined) {
      record.postalCode = changes.postal_code;
    }
    if (changes.city !== undefined) {
      record.city = changes.city;
    }
  },

  async linkServices(clientId: number, serviceIds: number[]) {
    const record = findClientRecord(clientId);
    const linked: number[] = [];
    for (const serviceId of serviceIds) {
      findServiceRecord(serviceId);
      if (!linked.includes(serviceId)) {
        linked.push(serviceId);
      }
    }
    record.serviceIds = linked;
  },

  async archiveClient(clientId: number) {
    findClientRecord(clientId).archived = true;
  },

  async restoreClient(clientId: number) {
    findClientRecord(clientId).archived = false;
  },

  async loadClientRoutes(clientId: number) {
    findClientRecord(clientId);
    const routes: SavedRoute[] = [];
    for (const route of routesOfClient(clientId)) {
      routes.push(route);
    }
    for (const route of ownRoutes) {
      if (route.clientIds && route.clientIds.includes(clientId)) {
        routes.push(route);
      }
    }
    return copyRoutes(routes);
  },
};

/** The preview service data: the same records the visit views list. */
export const previewServiceGateway: ServiceGateway = {
  isPreview: true,

  async loadServices() {
    const services: ServiceRecord[] = [];
    for (const record of serviceRecords) {
      services.push({ ...record });
    }
    return services;
  },

  async createService(request: ServiceCreateRequest) {
    nextServiceId += 1;
    serviceRecords.push({
      id: nextServiceId,
      name: request.name,
      description: request.description,
      defaultHourlyRate: request.default_hourly_rate,
      archived: false,
    });
    return { id: nextServiceId };
  },

  async updateService(serviceId: number, changes: ServiceUpdateRequest) {
    const record = findServiceRecord(serviceId);
    if (changes.name !== undefined) {
      record.name = changes.name;
    }
    if (changes.description !== undefined) {
      record.description = changes.description;
    }
    if (changes.default_hourly_rate !== undefined) {
      record.defaultHourlyRate = changes.default_hourly_rate;
    }
  },

  async archiveService(serviceId: number) {
    findServiceRecord(serviceId).archived = true;
  },

  async restoreService(serviceId: number) {
    findServiceRecord(serviceId).archived = false;
  },
};

function copyVisit(record: VisitRecord): VisitRecord {
  return { ...record };
}

/** The preview calendar always loads every visit, so a range is not needed, and it can change them. */
export interface PreviewVisitCalendarGateway extends VisitCalendarGateway {
  loadVisits(range?: VisitRange): Promise<VisitRecord[]>;
  readonly updateVisit: (visitId: number, changes: VisitRecordChanges) => Promise<void>;
  readonly cancelVisit: (visitId: number) => Promise<void>;
  readonly deleteVisit: (visitId: number) => Promise<void>;
}

/**
 * The preview calendar data: the same visit store as the visit forms, with the names of the
 * same client and service records, so a renamed client shows everywhere.
 */
export const previewVisitCalendarGateway: PreviewVisitCalendarGateway = {
  isPreview: true,
  loadsEveryVisit: true,

  // The preview data is small, so every visit is given whatever the range.
  async loadVisits() {
    const visits: VisitRecord[] = [];
    for (const record of visitStore()) {
      visits.push(copyVisit(record));
    }
    return visits;
  },

  async loadVisit(visitId: number) {
    for (const record of visitStore()) {
      if (record.id === visitId) {
        return copyVisit(record);
      }
    }
    return null;
  },

  async loadOptions() {
    return { clients: allClientNames(), services: allServiceNames() };
  },

  async updateVisit(visitId, changes) {
    const record = findVisitRecord(visitId);
    if (changes.clientId !== undefined) {
      findClientRecord(changes.clientId);
      record.clientId = changes.clientId;
    }
    if (changes.serviceId !== undefined) {
      findServiceRecord(changes.serviceId);
      record.serviceId = changes.serviceId;
    }
    if (changes.plannedWeek !== undefined) {
      record.plannedWeek = changes.plannedWeek;
    }
    if (changes.plannedDate !== undefined) {
      record.plannedDate = changes.plannedDate;
    }
    if (changes.plannedAt !== undefined) {
      record.plannedAt = changes.plannedAt;
    }
    if (changes.plannedDurationMinutes !== undefined) {
      record.plannedDurationMinutes = changes.plannedDurationMinutes;
    }
    if (changes.startedAt !== undefined) {
      record.startedAt = changes.startedAt;
    }
    if (changes.endedAt !== undefined) {
      record.endedAt = changes.endedAt;
    }
    if (changes.price !== undefined) {
      record.price = changes.price;
    }
    if (changes.priority !== undefined) {
      record.priority = changes.priority;
    }
    if (changes.description !== undefined) {
      record.description = changes.description;
    }
    if (changes.note !== undefined) {
      record.note = changes.note;
    }
  },

  async cancelVisit(visitId) {
    const record = findVisitRecord(visitId);
    if (record.status !== 'planned') {
      throw new VisitGatewayError('invalid');
    }
    record.status = 'cancelled';
  },

  async deleteVisit(visitId) {
    const record = findVisitRecord(visitId);
    visitRecords.splice(visitRecords.indexOf(record), 1);
  },
};
