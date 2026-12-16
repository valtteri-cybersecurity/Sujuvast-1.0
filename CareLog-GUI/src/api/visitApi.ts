// HTTP implementation of the visit gateway. It is connected once authentication
// provides a session and the selected organization.
import { VisitGatewayError } from '../features/visits/visitGateway';
import { decimalInCents } from '../features/visits/visitRules';
import type { VisitGateway } from '../features/visits/visitGateway';
import { createHttpAliasClientGateway } from './aliasClientApi';
import type {
  ClientOption,
  CompletedVisitRequest,
  PlannedVisitRequest,
  PlannedVisitSummary,
  SavedRoute,
  ServiceOption,
  VisitCompletionRequest,
  VisitTripRequest,
} from '../types/visit';
import { asRows, createOrganizationRequests, isValidId, textOrNull } from './organizationRequests';
import type { OrganizationRequests } from './organizationRequests';

interface PlannedVisitRow {
  id: unknown;
  client_id: unknown;
  service_id: unknown;
  planned_week: unknown;
  planned_date: unknown;
  planned_at: unknown;
  planned_duration_minutes: unknown;
  price: unknown;
}

interface TripRow {
  id: unknown;
  start_location: unknown;
  destination: unknown;
  distance_km: unknown;
}

// Only what the completion view shows is kept; the description and the priority are dropped.
function toPlannedVisit(row: PlannedVisitRow): PlannedVisitSummary {
  if (!isValidId(row.id) || !isValidId(row.client_id) || !isValidId(row.service_id)) {
    throw new VisitGatewayError('unavailable');
  }
  let duration: number | null = null;
  if (typeof row.planned_duration_minutes === 'number' && Number.isInteger(row.planned_duration_minutes)) {
    duration = row.planned_duration_minutes;
  }
  // A price that is not a plain decimal is not shown, so no result is counted from it.
  let price: string | null = null;
  if (typeof row.price === 'string' && decimalInCents(row.price) !== null) {
    price = row.price;
  }
  return {
    id: row.id,
    clientId: row.client_id,
    serviceId: row.service_id,
    plannedWeek: textOrNull(row.planned_week),
    plannedDate: textOrNull(row.planned_date),
    plannedAt: textOrNull(row.planned_at),
    plannedDurationMinutes: duration,
    price,
  };
}

/**
 * A saved trip of a client is one leg without a name, a default flag or stops, so it
 * becomes a route of one leg that is never preselected.
 */
function toClientRoute(row: TripRow): SavedRoute {
  if (!isValidId(row.id) || typeof row.start_location !== 'string' || typeof row.destination !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  let distance: string | null = null;
  if (typeof row.distance_km === 'string') {
    distance = row.distance_km;
  }
  return {
    id: `client-${row.id}`,
    kind: 'client',
    name: '',
    isDefault: false,
    legs: [{ from: row.start_location, to: row.destination, distanceKm: distance }],
  };
}

/** Service options are profile independent; the Alias backend has no visit contract yet. */
async function loadServiceOptions(requests: OrganizationRequests): Promise<ServiceOption[]> {
  const serviceRows = asRows(await requests.read<unknown>('/v1/services'));
  const services: ServiceOption[] = [];
  for (const row of serviceRows) {
    const rate = row.default_hourly_rate;
    if (!isValidId(row.id) || typeof row.name !== 'string' || (rate !== null && typeof rate !== 'string')) {
      throw new VisitGatewayError('unavailable');
    }
    services.push({ id: row.id, name: row.name, defaultHourlyRate: textOrNull(rate) });
  }
  return services;
}

function unsupportedAliasVisitOperation(): never {
  throw new VisitGatewayError('forbidden');
}

/** The saved trips of a client as one-leg routes. Shared with the client views. */
export async function loadClientTrips(
  requests: OrganizationRequests,
  clientId: number,
): Promise<SavedRoute[]> {
  // The id is checked before it becomes part of an address.
  if (!isValidId(clientId)) {
    throw new VisitGatewayError('invalid');
  }
  const rows = asRows(await requests.read<unknown>(`/v1/clients/${clientId}/trips`));
  const routes: SavedRoute[] = [];
  for (const row of rows) {
    routes.push(toClientRoute(row as unknown as TripRow));
  }
  return routes;
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpVisitGateway(organizationId: number): VisitGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    // No map service is connected yet, and the backend keeps no errand places.
    errandSearch: null,
    places: null,

    async loadOptions() {
      const clientRows = asRows(await requests.read<unknown>('/v1/clients'));
      const services = await loadServiceOptions(requests);

      // Only what the forms show is kept; contact details are dropped here.
      const clients: ClientOption[] = [];
      for (const row of clientRows) {
        if (!isValidId(row.id) || typeof row.first_name !== 'string' || typeof row.last_name !== 'string') {
          throw new VisitGatewayError('unavailable');
        }
        clients.push({ id: row.id, name: `${row.first_name} ${row.last_name}` });
      }
      return { clients, services };
    },

    async createPlannedVisit(request: PlannedVisitRequest) {
      const created = await requests.write<{ id: number }>('/v1/visits/planned', 'POST', request);
      if (!Number.isInteger(created?.id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: created.id };
    },

    async loadPlannedVisits() {
      const rows = asRows(await requests.read<unknown>('/v1/visits/planned'));
      const visits: PlannedVisitSummary[] = [];
      for (const row of rows) {
        visits.push(toPlannedVisit(row as unknown as PlannedVisitRow));
      }
      return visits;
    },

    async completeVisit(visitId: number, request: VisitCompletionRequest) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/visits/${visitId}/complete`, 'POST', request);
    },

    async createCompletedVisit(request: CompletedVisitRequest) {
      const created = await requests.write<{ id: number }>('/v1/visits/completed', 'POST', request);
      if (!isValidId(created?.id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: created.id };
    },

    async saveVisitTrip(visitId: number, request: VisitTripRequest) {
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/visits/${visitId}/trip`, 'PUT', request);
    },

    async loadClientRoutes(clientId: number) {
      return loadClientTrips(requests, clientId);
    },

    // The backend has no own routes yet.
    async loadOwnRoutes() {
      return null;
    },

    // The backend has no storage for the route of a planned visit yet.
    async rememberPlannedRoute() {
      return false;
    },

    async loadPlannedRoute() {
      return null;
    },
  };
}

/**
 * Alias has protected nickname storage, but the backend visit and trip contract is still
 * Business-only. Reads clients through the Alias gateway; all visit and route actions fail
 * closed until the backend provides profile-aware Alias visit support.
 */
export function createHttpAliasVisitGateway(organizationId: number): VisitGateway {
  const aliasClients = createHttpAliasClientGateway(organizationId);
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    errandSearch: null,
    places: null,

    async loadOptions() {
      const records = await aliasClients.loadClients();
      const services = await loadServiceOptions(requests);
      const clients: ClientOption[] = [];
      for (const record of records) {
        if (!record.archived) {
          clients.push({ id: record.id, name: record.nickname });
        }
      }
      return { clients, services };
    },

    async createPlannedVisit() {
      return unsupportedAliasVisitOperation();
    },
    async loadPlannedVisits() {
      return unsupportedAliasVisitOperation();
    },
    async completeVisit() {
      return unsupportedAliasVisitOperation();
    },
    async createCompletedVisit() {
      return unsupportedAliasVisitOperation();
    },
    async saveVisitTrip() {
      return unsupportedAliasVisitOperation();
    },
    async loadClientRoutes(clientId: number) {
      if (!isValidId(clientId)) {
        throw new VisitGatewayError('invalid');
      }
      return unsupportedAliasVisitOperation();
    },
    async loadOwnRoutes() {
      return unsupportedAliasVisitOperation();
    },
    async rememberPlannedRoute() {
      return unsupportedAliasVisitOperation();
    },
    async loadPlannedRoute() {
      return unsupportedAliasVisitOperation();
    },
  };
}
