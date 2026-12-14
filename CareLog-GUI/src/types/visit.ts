import type { VisitReceipt } from './receipt';

export interface ClientOption {
  id: number;
  name: string;
  /**
   * The usual service of the client. The backend has no such field yet, so the HTTP
   * gateway never sets it; only the preview data does.
   */
  defaultServiceId?: number;
  /** Where the client lives, for an errand search. Only the preview data has it. */
  travel?: ClientTravel;
}

/** Preview data only. */
export interface ClientTravel {
  /** The address or area given to an errand search. Never the client's name. */
  area: string;
}

export interface ServiceOption {
  id: number;
  name: string;
  /** Decimal string as returned by the backend, or null when the service has no rate. */
  defaultHourlyRate: string | null;
  /**
   * Usual length of the service in minutes. The backend has no such field yet, so the
   * HTTP gateway never sets it; only the preview data does.
   */
  defaultDurationMinutes?: number;
}

export interface VisitOptions {
  clients: ClientOption[];
  services: ServiceOption[];
}

/** Matches the backend PlannedVisitCreate schema. Extra fields are rejected there. */
export interface PlannedVisitRequest {
  client_id: number;
  service_id: number;
  planned_date: string;
  planned_at: string;
  planned_duration_minutes?: number;
  /** 1 = urgent, 2 = normal (the backend default), 3 = not urgent. */
  priority?: number;
  description?: string;
  price?: string;
  note?: string;
}

/** The fields of a planned visit that the completion view shows. */
export interface PlannedVisitSummary {
  id: number;
  clientId: number;
  serviceId: number;
  /** YYYY-MM-DD, or null. */
  plannedWeek: string | null;
  plannedDate: string | null;
  /** UTC instant as an ISO string, or null when no time was planned. */
  plannedAt: string | null;
  plannedDurationMinutes: number | null;
  /** The hourly price of the visit as a decimal string, for example 32.00, or null. */
  price: string | null;
}

/** Matches the fields of the backend VisitComplete schema that the view sends. */
export interface VisitCompletionRequest {
  started_at: string;
  ended_at: string;
  note?: string;
}

/**
 * Matches the fields of the backend CompletedVisitCreate schema that the view sends.
 * The distance is never sent here; the trip is saved separately.
 */
export interface CompletedVisitRequest {
  client_id: number;
  service_id: number;
  started_at: string;
  ended_at: string;
  price?: string;
  note?: string;
}

/** Matches the backend TripCreate schema. A null distance means unknown. */
export interface TripLegRequest {
  start_location: string;
  destination: string;
  distance_km: string | null;
}

/** Matches the backend VisitTripUpdate schema. The list replaces the whole trip. */
export interface VisitTripRequest {
  legs: TripLegRequest[];
}

export type VisitMode = 'quick' | 'detailed' | 'complete';

export type DateChoice = 'today' | 'tomorrow' | 'other';

export interface VisitDraft {
  clientId: string;
  serviceId: string;
  price: string;
  dateChoice: DateChoice;
  otherDate: string;
  startTime: string;
  endTime: string;
  note: string;
}

export type VisitField =
  | 'clientId'
  | 'serviceId'
  | 'price'
  | 'otherDate'
  | 'startTime'
  | 'endTime'
  | 'note'
  | 'description';

export type VisitErrors = Partial<Record<VisitField, string>>;

/** One leg of a route: a planned stop or a leg of the driven trip. */
export interface RouteLegDraft {
  /** Identifies the row on the screen only. */
  key: number;
  from: string;
  to: string;
  /** Kilometres as typed. Used only for the driven trip. */
  distance: string;
}

export type RouteKind = 'client' | 'own' | 'manual';

/** One leg of a saved route. The way out and the way back can have different lengths. */
export interface SavedRouteLeg {
  from: string;
  to: string;
  /** Decimal string such as 4.20, or null when unknown. */
  distanceKm: string | null;
  /** Estimated driving minutes. Only the preview data has them. */
  minutes?: number;
}

export interface SavedRoute {
  /** Unique over both kinds, for example client-3 or own-1. */
  id: string;
  kind: 'client' | 'own';
  /** Empty when the backend has no name for the route. */
  name: string;
  /** The home visit of the client (Koti → asiakas → Koti): listed first and chosen by default. */
  isDefault: boolean;
  legs: SavedRouteLeg[];
  /** The clients an own route visits. Only the preview data has them. */
  clientIds?: number[];
  /** The client a client route belongs to. Only the preview data has it. */
  clientId?: number;
  /** The user's own description of the route. Only the preview data has it. */
  description?: string;
}

/** An errand destination found by a search, before the user gives it a name of their own. */
export interface ErrandPlace {
  id: string;
  name: string;
  address: string;
}

/**
 * A saved errand place. The route menus show the user's own name for it, never the long
 * address. Routes keep copies of the names they use, so a changed place never changes them.
 */
export interface SavedPlace {
  id: string;
  /** The user's own name, for example Hilman lähikauppa. */
  alias: string;
  /** For example S-market Esimerkkilä; empty when not known. */
  officialName: string;
  /** Empty when not known. */
  address: string;
  /** The client the place belongs to, or null for a place of every client. */
  clientId: number | null;
}

/**
 * none: nothing chosen yet; auto: the default chosen by the view; planned: the route the
 * user chose when the visit was planned; user: chosen or edited by the user now.
 */
export type RouteOrigin = 'none' | 'auto' | 'planned' | 'user';

export interface RouteSelection {
  kind: RouteKind;
  /**
   * The chosen saved route of a client or own kind. For a manual route, the saved route
   * its legs were copied from; empty when the legs were typed or searched.
   */
  routeId: string;
  /**
   * Rows of a manual route, made from its places; the kilometres can be corrected. A copy
   * of a saved route keeps the saved kilometres.
   */
  legs: RouteLegDraft[];
  /** Name of a manual route copied from a saved route; empty when chosen place by place. */
  name: string;
  /**
   * A manual route by the names of its places: the start (Koti by default), the stops and
   * the destination. An empty name is a place not chosen yet.
   */
  places: string[];
  /** A manual route returns from the destination to the start. */
  includeReturn: boolean;
  origin: RouteOrigin;
}

/** A copy of the route chosen when a visit was planned. */
export interface PlannedRoute {
  kind: RouteKind;
  routeId: string;
  name: string;
  legs: SavedRouteLeg[];
}

/** Inputs of the detailed view that quick entry never sends. */
export interface PlanExtras {
  priority: number;
  description: string;
  /** Kirjaa matka of the detailed view: on by default. */
  tripOn: boolean;
  /** Planning only. The backend has no storage for a planned route. */
  route: RouteSelection;
}

/** An extra cost of a visit. Shown only; there is no storage for it yet. */
export interface ExtraCostDraft {
  key: number;
  amount: string;
  description: string;
}

/** A completed visit entered by hand, without a planned visit. */
export interface ManualCompletionDraft {
  clientId: string;
  serviceId: string;
  price: string;
  date: string;
  startTime: string;
  endTime: string;
  /** The exact moment behind a default end, so that an autumn clock time stays exact. */
  endInstant: string;
  endEdited: boolean;
  costs: ExtraCostDraft[];
}

export interface CompletionDraft {
  visitId: string;
  /** A copy of the chosen visit, so that its plan is known also while the list reloads. */
  chosenVisit: PlannedVisitSummary | null;
  startDate: string;
  startTime: string;
  /**
   * The exact moment behind a filled-in start, or empty. A clock time that occurs twice
   * in the autumn keeps the right occurrence while the shown time is unchanged.
   */
  startInstant: string;
  endDate: string;
  endTime: string;
  /** As startInstant, for the end. */
  endInstant: string;
  /** True once the user has changed the end; a default end never replaces it then. */
  endEdited: boolean;
  note: string;
  /** Receipts added for this visit; saved, linked to the visit, after the visit was saved. */
  receipts: VisitReceipt[];
  route: RouteSelection;
  /** Kirjaa matka: on by default; the shown route is saved only when the visit is confirmed. */
  tripConfirmed: boolean;
  /** Täytä manuaalisesti: the visit is entered by hand instead of chosen from the plan. */
  manual: boolean;
  manualDraft: ManualCompletionDraft;
}

/** Errors of the completion view, keyed by the id of the invalid field. */
export type FieldErrors = Record<string, string>;
