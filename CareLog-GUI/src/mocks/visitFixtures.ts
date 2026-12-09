// Synthetic data for the development preview only. Never part of a production build.
import type { ErrandSearchProvider, PlaceBook, VisitGateway } from '../features/visits/visitGateway';
import type { ErrandPlace, PlannedRoute, PlannedVisitRequest, PlannedVisitSummary, SavedRoute } from '../types/visit';
import { addDays, dateInVisitZone, toInstant } from '../features/visits/visitTime';

// The example visits are placed relative to today, so that they can always be completed.
function examplePlannedVisits(now: Date): PlannedVisitSummary[] {
  const today = dateInVisitZone(now);
  const yesterday = addDays(today, -1);
  const twoDaysAgo = addDays(today, -2);
  const weekday = (new Date(`${today}T00:00:00Z`).getUTCDay() + 6) % 7;
  const monday = addDays(today, -weekday);
  const yesterdayAfternoon = toInstant(yesterday, 14 * 60);

  let plannedAt: string | null = null;
  if (yesterdayAfternoon) {
    plannedAt = yesterdayAfternoon.toISOString();
  }

  return [
    {
      id: 101,
      clientId: 1,
      serviceId: 1,
      plannedWeek: null,
      plannedDate: yesterday,
      plannedAt,
      plannedDurationMinutes: 60,
      price: '32.00',
    },
    {
      id: 102,
      clientId: 2,
      serviceId: 2,
      plannedWeek: null,
      plannedDate: twoDaysAgo,
      plannedAt: null,
      plannedDurationMinutes: null,
      price: '45.50',
    },
    {
      id: 103,
      clientId: 1,
      serviceId: 3,
      plannedWeek: monday,
      plannedDate: null,
      plannedAt: null,
      plannedDurationMinutes: null,
      price: null,
    },
  ];
}

// Synthetic routes between the example places below. The home visit of each client comes
// first and is the default; the way out and the way back differ on purpose.
const clientRoutes: SavedRoute[] = [
  {
    id: 'client-1',
    kind: 'client',
    name: 'Kotikäynti',
    isDefault: true,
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
    legs: [
      { from: 'Koti', to: 'Esimerkkiasiakas 2', distanceKm: '8.10', minutes: 12 },
      { from: 'Esimerkkiasiakas 2', to: 'Koti', distanceKm: '8.30', minutes: 12 },
    ],
  },
];

const routeOwners: Record<string, number> = {
  'client-1': 1,
  'client-2': 1,
  'client-3': 1,
  'client-4': 2,
};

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
];

const errandPlaces: ErrandPlace[] = [
  { id: 'place-1', name: 'Esimerkkiapteekki', address: 'Esimerkkikatu 5, Esimerkkilä' },
  { id: 'place-2', name: 'S-market Esimerkkilä', address: 'Kauppakuja 1, Esimerkkilä' },
  { id: 'place-3', name: 'Esimerkkikirjasto', address: 'Kirjastonkatu 3, Esimerkkilä' },
  { id: 'place-4', name: 'Esimerkkiposti', address: 'Postitie 8, Esimerkkilä' },
];

// Example positions in kilometres, from which the example distances are counted. They are
// not real places and no map service is used.
const examplePositions: Record<string, { x: number; y: number }> = {
  Koti: { x: 0, y: 0 },
  'Esimerkkiasiakas 1': { x: 5.2, y: 0 },
  'Esimerkkiasiakas 2': { x: 0, y: -8.2 },
  Toimisto: { x: -12, y: 0 },
  'place-1': { x: 6, y: 3 },
  'place-2': { x: 5.2, y: 1.4 },
  'place-3': { x: 7.5, y: 1 },
  'place-4': { x: 3.5, y: 1.8 },
};

// Errand places the user has named, by name, with the found place behind each.
const namedPlaces: { name: string; placeId: string }[] = [
  { name: 'Hilman lähikauppa', placeId: 'place-2' },
  { name: 'Hilman apteekki', placeId: 'place-1' },
];

function examplePosition(name: string): { x: number; y: number } | null {
  if (examplePositions[name]) {
    return examplePositions[name];
  }
  for (const named of namedPlaces) {
    if (named.name === name) {
      return examplePositions[named.placeId];
    }
  }
  return null;
}

/** Example distances only: straight lines between the example positions, to 0,1 km. */
const previewPlaces: PlaceBook = {
  isPreview: true,

  async loadPlaces() {
    const names: string[] = [];
    for (const named of namedPlaces) {
      names.push(named.name);
    }
    return names;
  },

  async addPlace(found, name) {
    namedPlaces.push({ name, placeId: found.id });
  },

  distanceKm(from, to) {
    const start = examplePosition(from);
    const end = examplePosition(to);
    if (!start || !end) {
      return null;
    }
    const tenths = Math.round(Math.hypot(end.x - start.x, end.y - start.y) * 10);
    return `${Math.floor(tenths / 10)}.${tenths % 10}0`;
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

// The preview keeps these in memory only, for as long as the page is open. Nothing runs
// when the module loads, so that a production build can leave all of it out.
const createdVisits: PlannedVisitSummary[] = [];
const completedIds: number[] = [];
const rememberedRoutes: { visitId: number; route: PlannedRoute }[] = [];
let nextVisitId = 1000;

// The planned visit of yesterday was planned with a route other than the default one.
function examplePlannedRoute(visitId: number): PlannedRoute | null {
  if (visitId !== 101) {
    return null;
  }
  return { kind: 'client', routeId: 'client-3', name: 'Hilman apteekkikäynti', legs: clientRoutes[2].legs };
}

function copyRoutes(routes: SavedRoute[]): SavedRoute[] {
  const copies: SavedRoute[] = [];
  for (const route of routes) {
    const legs = [];
    for (const leg of route.legs) {
      legs.push({ ...leg });
    }
    copies.push({ ...route, legs });
  }
  return copies;
}

function createdVisit(id: number, request: PlannedVisitRequest): PlannedVisitSummary {
  let duration: number | null = null;
  if (request.planned_duration_minutes !== undefined) {
    duration = request.planned_duration_minutes;
  }
  return {
    id,
    clientId: request.client_id,
    serviceId: request.service_id,
    plannedWeek: null,
    plannedDate: request.planned_date,
    plannedAt: request.planned_at,
    plannedDurationMinutes: duration,
    price: request.price ?? null,
  };
}

export const previewVisitGateway: VisitGateway = {
  isPreview: true,
  errandSearch: previewErrandSearch,
  places: previewPlaces,

  async loadOptions() {
    return {
      clients: [
        {
          id: 1,
          name: 'Esimerkkiasiakas 1',
          defaultServiceId: 1,
          travel: { area: 'Esimerkkikatu 1, Esimerkkilä' },
        },
        { id: 2, name: 'Esimerkkiasiakas 2', defaultServiceId: 2 },
      ],
      services: [
        { id: 1, name: 'Asiakaskäynti', defaultHourlyRate: '32.00', defaultDurationMinutes: 45 },
        { id: 2, name: 'Asennustyö', defaultHourlyRate: '45.50', defaultDurationMinutes: 90 },
        { id: 3, name: 'Konsultointi', defaultHourlyRate: null },
      ],
    };
  },

  async createPlannedVisit(request) {
    nextVisitId += 1;
    createdVisits.push(createdVisit(nextVisitId, request));
    return { id: nextVisitId };
  },

  async loadPlannedVisits() {
    const visits: PlannedVisitSummary[] = [];
    for (const visit of examplePlannedVisits(new Date())) {
      if (!completedIds.includes(visit.id)) {
        visits.push(visit);
      }
    }
    for (const visit of createdVisits) {
      if (!completedIds.includes(visit.id)) {
        visits.push({ ...visit });
      }
    }
    return visits;
  },

  async completeVisit(visitId) {
    completedIds.push(visitId);
  },

  async createCompletedVisit() {
    nextVisitId += 1;
    return { id: nextVisitId };
  },

  async saveVisitTrip() {
    return undefined;
  },

  async loadClientRoutes(clientId) {
    const routes: SavedRoute[] = [];
    for (const route of clientRoutes) {
      if (routeOwners[route.id] === clientId) {
        routes.push(route);
      }
    }
    return copyRoutes(routes);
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
