import type {
  CompletedVisitRequest,
  ErrandPlace,
  PlannedRoute,
  PlannedVisitRequest,
  PlannedVisitSummary,
  SavedRoute,
  VisitCompletionRequest,
  VisitOptions,
  VisitTripRequest,
} from '../../types/visit';

/** What an errand search receives: never a client's name or any other personal detail. */
export interface ErrandSearchQuery {
  text: string;
  /** The address or area around which places are searched. */
  area: string;
}

/** Finds one-off errand destinations, for example from a map service in the future. */
export interface ErrandSearchProvider {
  /** True when the results are examples and no map service is used. */
  readonly isPreview: boolean;
  search(query: ErrandSearchQuery): Promise<ErrandPlace[]>;
}

/** Errand places kept under the user's own names, and the distances between places. */
export interface PlaceBook {
  /** True when the distances are examples and no map service is used. */
  readonly isPreview: boolean;
  /** The saved errand places, each by the name the user gave it. */
  loadPlaces(): Promise<string[]>;
  /** Keeps a found place under the user's own name. */
  addPlace(found: ErrandPlace, name: string): Promise<void>;
  /** The distance between two places by name as a decimal string, or null when unknown. */
  distanceKm(from: string, to: string): string | null;
}

/** The only way the visit views reach data. Organization scope is fixed by the implementation. */
export interface VisitGateway {
  /** True when nothing is sent to a server. The views must say so after a save. */
  readonly isPreview: boolean;
  /** Null when no errand search is available. */
  readonly errandSearch: ErrandSearchProvider | null;
  /** Null when places cannot be kept and no distances are known. */
  readonly places: PlaceBook | null;
  loadOptions(): Promise<VisitOptions>;
  createPlannedVisit(request: PlannedVisitRequest): Promise<{ id: number }>;
  /** The planned visits the signed-in user may complete. */
  loadPlannedVisits(): Promise<PlannedVisitSummary[]>;
  /** Marks a planned visit as completed. */
  completeVisit(visitId: number, request: VisitCompletionRequest): Promise<void>;
  /** Saves a visit that was not planned directly as completed. */
  createCompletedVisit(request: CompletedVisitRequest): Promise<{ id: number }>;
  /** Saves the driven trip of a visit. Repeating the same request is safe. */
  saveVisitTrip(visitId: number, request: VisitTripRequest): Promise<void>;
  /** The saved routes of a client. */
  loadClientRoutes(clientId: number): Promise<SavedRoute[]>;
  /** The user's own routes, or null when own routes are not available yet. */
  loadOwnRoutes(): Promise<SavedRoute[] | null>;
  /** Keeps the route of a planned visit. Resolves to false when it cannot be kept. */
  rememberPlannedRoute(visitId: number, route: PlannedRoute): Promise<boolean>;
  /** The route kept for a planned visit, or null. */
  loadPlannedRoute(visitId: number): Promise<PlannedRoute | null>;
}

export type VisitErrorKind =
  | 'invalid'
  | 'unauthorized'
  | 'forbidden'
  | 'not-found'
  | 'rate-limited'
  | 'unavailable'
  /** The save may or may not have happened. */
  | 'unknown-outcome';

export class VisitGatewayError extends Error {
  readonly kind: VisitErrorKind;

  constructor(kind: VisitErrorKind) {
    super(kind);
    this.name = 'VisitGatewayError';
    this.kind = kind;
  }
}

const errorMessages: Record<VisitErrorKind, string> = {
  invalid: 'Palvelu ei hyväksynyt tietoja. Tarkista käynnin tiedot.',
  unauthorized: 'Istunto on päättynyt. Kirjaudu uudelleen.',
  forbidden: 'Sinulla ei ole oikeutta tähän toimintoon.',
  'not-found': 'Valittua asiakasta tai palvelua ei enää löydy.',
  'rate-limited': 'Pyyntöjä on liikaa. Odota hetki ja yritä uudelleen.',
  unavailable: 'Palvelu ei ole juuri nyt käytettävissä. Yritä myöhemmin uudelleen.',
  'unknown-outcome':
    'Tallennuksen onnistumista ei voitu varmistaa. Tarkista käynnit ennen uutta yritystä, ettei käynti tallennu kahdesti.',
};

export function getVisitErrorMessage(kind: VisitErrorKind): string {
  return errorMessages[kind];
}

/** The error kind of a failed gateway call; anything else may have saved something. */
export function errorKindOf(error: unknown): VisitErrorKind {
  if (error instanceof VisitGatewayError) {
    return error.kind;
  }
  return 'unknown-outcome';
}
