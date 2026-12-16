// HTTP implementation of the route register. The backend keeps only the saved trips of a client
// (GET/POST /v1/clients/{id}/trips, PATCH/DELETE /v1/trips/{id}): one leg without a name or a
// description. Own routes and errand places have no backend, so they are not offered, and no
// address is ever sent.
import type { PlaceRequest, RouteClient, RouteGateway, RouteRequest } from '../features/routes/routeGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import type { SavedRoute } from '../types/visit';
import { asRows, createOrganizationRequests, isValidId } from './organizationRequests';
import { loadClientTrips } from './visitApi';

const CLIENT_ROUTE_PREFIX = 'client-';

/** The name a saved trip is shown with, as the backend keeps none. */
export function tripName(from: string, to: string): string {
  return `${from} – ${to}`;
}

function tripIdOf(routeId: string): number {
  if (!routeId.startsWith(CLIENT_ROUTE_PREFIX)) {
    throw new VisitGatewayError('invalid');
  }
  const text = routeId.slice(CLIENT_ROUTE_PREFIX.length);
  for (const character of text) {
    if (character < '0' || character > '9') {
      throw new VisitGatewayError('invalid');
    }
  }
  const id = Number(text);
  if (!isValidId(id)) {
    throw new VisitGatewayError('invalid');
  }
  return id;
}

/**
 * The body of a saved trip. Anything the backend cannot keep is refused before a request, so
 * nothing the user typed is dropped silently: more than one leg, an own route, a description, or
 * a name other than the one the trip is shown with.
 */
function tripBody(request: RouteRequest): Record<string, unknown> {
  if (request.kind !== 'client' || request.legs.length !== 1) {
    throw new VisitGatewayError('invalid');
  }
  if (request.description.trim() !== '') {
    throw new VisitGatewayError('invalid');
  }
  const leg = request.legs[0];
  const from = leg.from.trim();
  const to = leg.to.trim();
  if (!from || !to) {
    throw new VisitGatewayError('invalid');
  }
  const name = request.name.trim();
  if (name !== '' && name !== tripName(from, to)) {
    throw new VisitGatewayError('invalid');
  }
  return { start_location: from, destination: to, distance_km: leg.distanceKm };
}

function placesUnavailable(): never {
  throw new VisitGatewayError('unavailable');
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpRouteGateway(organizationId: number): RouteGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    // No map service is connected.
    errandSearch: null,

    async load() {
      // Sujuvast 1.0 names a client only by the nickname.
      const clients: RouteClient[] = [];
      for (const row of asRows(await requests.read<unknown>('/v1/alias-clients'))) {
        if (!isValidId(row.id) || typeof row.nickname !== 'string' || typeof row.archived !== 'boolean') {
          throw new VisitGatewayError('unavailable');
        }
        if (!row.archived) {
          clients.push({ id: row.id, name: row.nickname });
        }
      }
      const clientRoutes: SavedRoute[] = [];
      for (const client of clients) {
        for (const route of await loadClientTrips(requests, client.id)) {
          const leg = route.legs[0];
          clientRoutes.push({ ...route, clientId: client.id, name: tripName(leg.from, leg.to) });
        }
      }
      return { clients, clientRoutes, ownRoutes: [], places: [] };
    },

    async createRoute(request: RouteRequest) {
      const body = tripBody(request);
      if (!isValidId(request.clientId)) {
        throw new VisitGatewayError('invalid');
      }
      const created = await requests.write<unknown>(`/v1/clients/${request.clientId}/trips`, 'POST', body);
      let id: unknown = null;
      if (typeof created === 'object' && created !== null && !Array.isArray(created)) {
        id = (created as Record<string, unknown>).id;
      }
      // A save without a returned id cannot be confirmed.
      if (!isValidId(id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id: `${CLIENT_ROUTE_PREFIX}${id}` };
    },

    async updateRoute(routeId: string, request: RouteRequest) {
      const tripId = tripIdOf(routeId);
      await requests.write<unknown>(`/v1/trips/${tripId}`, 'PATCH', tripBody(request));
    },

    async deleteRoute(routeId: string) {
      const tripId = tripIdOf(routeId);
      await requests.write<unknown>(`/v1/trips/${tripId}`, 'DELETE', undefined);
    },

    async createPlace(request: PlaceRequest): Promise<{ id: string }> {
      void request;
      return placesUnavailable();
    },

    async updatePlace(placeId: string, request: PlaceRequest): Promise<void> {
      void placeId;
      void request;
      placesUnavailable();
    },

    async deletePlace(placeId: string): Promise<void> {
      void placeId;
      placesUnavailable();
    },

    // No distance service is connected; the user types the kilometres.
    distanceKm() {
      return null;
    },
  };
}
