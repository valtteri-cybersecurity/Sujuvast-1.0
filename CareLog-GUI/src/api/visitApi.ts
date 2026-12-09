// HTTP implementation of the visit gateway. It is connected once authentication
// provides a session and the selected organization.
import { VisitGatewayError } from '../features/visits/visitGateway';
import { decimalInCents } from '../features/visits/visitRules';
import type { VisitErrorKind, VisitGateway } from '../features/visits/visitGateway';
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
import { ApiError, apiClient } from './client';

const CSRF_COOKIE_NAME = '__Host-carelog_csrf';
// The largest id the backend accepts in a path.
const MAXIMUM_ID = 2147483647;

interface ClientRow {
  id: number;
  first_name: string;
  last_name: string;
}

interface ServiceRow {
  id: number;
  name: string;
  default_hourly_rate: string | null;
}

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

function readCookie(name: string): string {
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim();
    if (cookie.startsWith(`${name}=`)) {
      return cookie.slice(name.length + 1);
    }
  }
  return '';
}

function errorKind(error: unknown, isWrite: boolean): VisitErrorKind {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return 'unauthorized';
    }
    if (error.status === 403) {
      return 'forbidden';
    }
    if (error.status === 404) {
      return 'not-found';
    }
    if (error.status === 422) {
      return 'invalid';
    }
    if (error.status === 429) {
      return 'rate-limited';
    }
  }
  // A lost connection or a server error can follow a commit that succeeded.
  if (isWrite) {
    return 'unknown-outcome';
  }
  return 'unavailable';
}

function isValidId(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= MAXIMUM_ID;
}

function textOrNull(value: unknown): string | null {
  if (typeof value === 'string') {
    return value;
  }
  return null;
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

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpVisitGateway(organizationId: number): VisitGateway {
  if (!Number.isInteger(organizationId) || organizationId < 1) {
    throw new Error('Virheellinen organisaatio.');
  }
  const organizationHeaders = { 'X-Organization-Id': String(organizationId) };

  async function ensureCsrfToken(): Promise<string> {
    if (!readCookie(CSRF_COOKIE_NAME)) {
      await apiClient<void>('/v1/auth/csrf');
    }
    return readCookie(CSRF_COOKIE_NAME);
  }

  /** Sends a state-changing request with the CSRF token. */
  async function write<T>(path: string, method: string, body: unknown): Promise<T> {
    let token = '';
    try {
      token = await ensureCsrfToken();
    } catch (error) {
      // Nothing was sent yet, so this failure cannot have saved anything.
      throw new VisitGatewayError(errorKind(error, false));
    }
    if (!token) {
      throw new VisitGatewayError('unavailable');
    }

    try {
      return await apiClient<T>(path, {
        method,
        headers: { ...organizationHeaders, 'X-CSRF-Token': token },
        body: JSON.stringify(body),
      });
    } catch (error) {
      throw new VisitGatewayError(errorKind(error, true));
    }
  }

  return {
    isPreview: false,
    // No map service is connected yet, and the backend keeps no errand places.
    errandSearch: null,
    places: null,

    async loadOptions() {
      try {
        const clientRows = await apiClient<ClientRow[]>('/v1/clients', { headers: organizationHeaders });
        const serviceRows = await apiClient<ServiceRow[]>('/v1/services', { headers: organizationHeaders });

        // Only what the forms show is kept; contact details are dropped here.
        const clients: ClientOption[] = [];
        for (const row of clientRows) {
          clients.push({ id: row.id, name: `${row.first_name} ${row.last_name}` });
        }
        const services: ServiceOption[] = [];
        for (const row of serviceRows) {
          services.push({ id: row.id, name: row.name, defaultHourlyRate: row.default_hourly_rate });
        }
        return { clients, services };
      } catch (error) {
        throw new VisitGatewayError(errorKind(error, false));
      }
    },

    async createPlannedVisit(request: PlannedVisitRequest) {
      const created = await write<{ id: number }>('/v1/visits/planned', 'POST', request);
      if (!Number.isInteger(created?.id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: created.id };
    },

    async loadPlannedVisits() {
      let rows: unknown;
      try {
        rows = await apiClient<unknown>('/v1/visits/planned', { headers: organizationHeaders });
      } catch (error) {
        throw new VisitGatewayError(errorKind(error, false));
      }
      if (!Array.isArray(rows)) {
        throw new VisitGatewayError('unavailable');
      }
      const visits: PlannedVisitSummary[] = [];
      for (const row of rows) {
        if (typeof row !== 'object' || row === null) {
          throw new VisitGatewayError('unavailable');
        }
        visits.push(toPlannedVisit(row as PlannedVisitRow));
      }
      return visits;
    },

    async completeVisit(visitId: number, request: VisitCompletionRequest) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await write<void>(`/v1/visits/${visitId}/complete`, 'POST', request);
    },

    async createCompletedVisit(request: CompletedVisitRequest) {
      const created = await write<{ id: number }>('/v1/visits/completed', 'POST', request);
      if (!isValidId(created?.id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: created.id };
    },

    async saveVisitTrip(visitId: number, request: VisitTripRequest) {
      if (!isValidId(visitId)) {
        throw new VisitGatewayError('invalid');
      }
      await write<void>(`/v1/visits/${visitId}/trip`, 'PUT', request);
    },

    async loadClientRoutes(clientId: number) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(clientId)) {
        throw new VisitGatewayError('invalid');
      }
      let rows: unknown;
      try {
        rows = await apiClient<unknown>(`/v1/clients/${clientId}/trips`, { headers: organizationHeaders });
      } catch (error) {
        throw new VisitGatewayError(errorKind(error, false));
      }
      if (!Array.isArray(rows)) {
        throw new VisitGatewayError('unavailable');
      }
      const routes: SavedRoute[] = [];
      for (const row of rows) {
        if (typeof row !== 'object' || row === null) {
          throw new VisitGatewayError('unavailable');
        }
        routes.push(toClientRoute(row as TripRow));
      }
      return routes;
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
