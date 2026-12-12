import type { ErrandPlace, SavedPlace, SavedRoute, SavedRouteLeg } from '../../types/visit';
import type { ErrandSearchProvider } from '../visits/visitGateway';

/** An active client as the route register lists it. */
export interface RouteClient {
  id: number;
  name: string;
}

/** Everything the route register shows, loaded at once. */
export interface RouteRegisterData {
  clients: RouteClient[];
  /** The routes of every active client, each with its client. */
  clientRoutes: SavedRoute[];
  ownRoutes: SavedRoute[];
  places: SavedPlace[];
}

/** A new or changed route template. Only templates are saved here, never driven trips. */
export interface RouteRequest {
  kind: 'client' | 'own';
  /** The client of a client route; null for an own route. */
  clientId: number | null;
  name: string;
  /** The user's own description; empty when there is none. */
  description: string;
  legs: SavedRouteLeg[];
}

/** A new or changed errand place. */
export interface PlaceRequest {
  alias: string;
  officialName: string;
  address: string;
  clientId: number | null;
  /** The search result the place was made from, or null when it was typed. */
  found: ErrandPlace | null;
}

/**
 * The only way the route register reaches data. The backend has no route templates or saved
 * places yet, so only the development preview implements this. The home visit (Kotikäynti) of
 * a client is kept by the implementation: it is never removed or renamed.
 */
export interface RouteGateway {
  /** True when nothing is sent to a server and the distances are examples. */
  readonly isPreview: boolean;
  /** Finds places to name, or null when no search is available. */
  readonly errandSearch: ErrandSearchProvider | null;
  load(): Promise<RouteRegisterData>;
  createRoute(request: RouteRequest): Promise<{ id: string }>;
  updateRoute(routeId: string, request: RouteRequest): Promise<void>;
  deleteRoute(routeId: string): Promise<void>;
  createPlace(request: PlaceRequest): Promise<{ id: string }>;
  updatePlace(placeId: string, request: PlaceRequest): Promise<void>;
  deletePlace(placeId: string): Promise<void>;
  /** The distance between two places by name as a decimal string, or null when unknown. */
  distanceKm(from: string, to: string): string | null;
}
