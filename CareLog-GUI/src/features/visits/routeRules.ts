// Rules of the route choice. Saved distances are decimal strings, as the backend sends them.
import type {
  ClientOption,
  FieldErrors,
  PlannedRoute,
  RouteLegDraft,
  RouteSelection,
  SavedRoute,
  SavedRouteLeg,
  VisitTripRequest,
} from '../../types/visit';
import {
  HOME_PLACE,
  centsToDecimal,
  createEmptyRouteSelection,
  createRouteLeg,
  decimalInCents,
  isEmptyLeg,
} from './visitRules';

/** The value of the route menu that turns the route into a manual one. */
export const MANUAL_CHOICE = 'manual';

/** Finds the distance between two places by name, or null when it is not known. */
export type DistanceLookup = (from: string, to: string) => string | null;

/** Kilometres the Finnish way without trailing zeros, for example 1360 cents as 13,6 km. */
export function formatKm(cents: number): string {
  const whole = Math.floor(cents / 100);
  let decimals = String(cents % 100).padStart(2, '0');
  if (decimals.endsWith('0')) {
    decimals = decimals.slice(0, 1);
  }
  if (decimals === '0') {
    return `${whole} km`;
  }
  return `${whole},${decimals} km`;
}

/** A backend decimal as it is typed in a kilometre field, for example 4.20 as 4,20. */
export function kmInput(distance: string | null): string {
  if (distance === null) {
    return '';
  }
  return distance.replace('.', ',');
}

/** The places of a route in order: the start, every stop and the end. */
export function placesOf(legs: { from: string; to: string }[]): string[] {
  const places: string[] = [];
  for (const leg of legs) {
    const from = leg.from.trim();
    const to = leg.to.trim();
    if (places.length === 0 || places[places.length - 1] !== from) {
      places.push(from);
    }
    places.push(to);
  }
  return places;
}

function filledLegs(legs: RouteLegDraft[]): RouteLegDraft[] {
  const filled: RouteLegDraft[] = [];
  for (const leg of legs) {
    if (!isEmptyLeg(leg)) {
      filled.push(leg);
    }
  }
  return filled;
}

/** The name of a saved route, or its places when it has no name. */
export function routeTitle(route: SavedRoute): string {
  if (route.name.trim()) {
    return route.name;
  }
  return placesOf(route.legs).join(' → ');
}

export interface KmTotal {
  cents: number;
  /** False when the distance of some leg is unknown; the total is then only partial. */
  isComplete: boolean;
}

export function totalOfSavedLegs(legs: SavedRouteLeg[]): KmTotal {
  let cents = 0;
  let isComplete = true;
  for (const leg of legs) {
    let legCents: number | null = null;
    if (leg.distanceKm !== null) {
      legCents = decimalInCents(leg.distanceKm);
    }
    if (legCents === null) {
      isComplete = false;
    } else {
      cents += legCents;
    }
  }
  return { cents, isComplete };
}

/** The total of the filled rows. An empty or mistyped distance makes it partial. */
export function totalOfDraftLegs(legs: RouteLegDraft[]): KmTotal {
  let cents = 0;
  let isComplete = true;
  for (const leg of filledLegs(legs)) {
    let legCents: number | null = null;
    if (leg.distance.trim()) {
      legCents = decimalInCents(leg.distance);
    }
    if (legCents === null) {
      isComplete = false;
    } else {
      cents += legCents;
    }
  }
  return { cents, isComplete };
}

/** For example 13,6 km, or vähintään 5,2 km when some distance is unknown. */
export function describeTotal(total: KmTotal): string {
  if (total.isComplete) {
    return formatKm(total.cents);
  }
  if (total.cents === 0) {
    return 'km ei tiedossa';
  }
  return `vähintään ${formatKm(total.cents)}`;
}

export function findSavedRoute(routes: SavedRoute[] | null, id: string): SavedRoute | null {
  if (!routes || !id) {
    return null;
  }
  for (const route of routes) {
    if (route.id === id) {
      return route;
    }
  }
  return null;
}

/** The saved route a client or own selection points to. */
export function chosenSavedRoute(
  selection: RouteSelection,
  clientRoutes: SavedRoute[] | null,
  ownRoutes: SavedRoute[] | null,
): SavedRoute | null {
  if (selection.kind === 'client') {
    return findSavedRoute(clientRoutes, selection.routeId);
  }
  if (selection.kind === 'own') {
    return findSavedRoute(ownRoutes, selection.routeId);
  }
  return null;
}

/** The own route a selection uses, also when its legs were copied for a correction. */
export function chosenOwnRoute(selection: RouteSelection, ownRoutes: SavedRoute[] | null): SavedRoute | null {
  if (selection.kind === 'client') {
    return null;
  }
  return findSavedRoute(ownRoutes, selection.routeId);
}

/** Copies of saved legs as editable rows, so that a later edit never changes the saved route. */
export function savedLegsToDrafts(legs: SavedRouteLeg[]): RouteLegDraft[] {
  const rows: RouteLegDraft[] = [];
  for (const leg of legs) {
    const row = createRouteLeg(leg.from);
    row.to = leg.to;
    row.distance = kmInput(leg.distanceKm);
    rows.push(row);
  }
  return rows;
}

/** The rows a confirmed trip would send, or null while no route is chosen. */
export function selectedTripLegs(
  selection: RouteSelection,
  clientRoutes: SavedRoute[] | null,
  ownRoutes: SavedRoute[] | null,
): RouteLegDraft[] | null {
  if (selection.kind === 'manual') {
    if (filledLegs(selection.legs).length === 0) {
      return null;
    }
    return selection.legs;
  }
  const saved = chosenSavedRoute(selection, clientRoutes, ownRoutes);
  if (!saved) {
    return null;
  }
  return savedLegsToDrafts(saved.legs);
}

export interface RouteDetailParts {
  title: string;
  km: string;
}

/** The name and the total of the chosen route, or null when none is chosen. */
export function routeDetailParts(
  selection: RouteSelection,
  clientRoutes: SavedRoute[] | null,
  ownRoutes: SavedRoute[] | null,
): RouteDetailParts | null {
  if (selection.kind === 'manual') {
    const filled = filledLegs(selection.legs);
    if (filled.length === 0) {
      return null;
    }
    let title = selection.name.trim();
    if (!title) {
      title = placesOf(filled).join(' → ');
    }
    return { title, km: describeTotal(totalOfDraftLegs(filled)) };
  }
  const saved = chosenSavedRoute(selection, clientRoutes, ownRoutes);
  if (!saved) {
    return null;
  }
  return { title: routeTitle(saved), km: describeTotal(totalOfSavedLegs(saved.legs)) };
}

/** A short line about the chosen route, for example Hilman lähikauppa · 13,6 km. Empty when none. */
export function routeDetail(
  selection: RouteSelection,
  clientRoutes: SavedRoute[] | null,
  ownRoutes: SavedRoute[] | null,
): string {
  const parts = routeDetailParts(selection, clientRoutes, ownRoutes);
  if (!parts) {
    return '';
  }
  return `${parts.title} · ${parts.km}`;
}

/**
 * Chooses a manual route made of copies of the given legs, with the saved kilometres. Its
 * places come from the legs; a route that ends where it started returns there.
 */
export function copiedRoute(name: string, routeId: string, legs: SavedRouteLeg[]): RouteSelection {
  let places = placesOf(legs);
  let includeReturn = false;
  if (places.length > 2 && places[0] === places[places.length - 1]) {
    places = places.slice(0, -1);
    includeReturn = true;
  }
  if (places.length < 2) {
    places = [HOME_PLACE, ''];
  }
  return {
    kind: 'manual',
    routeId,
    legs: savedLegsToDrafts(legs),
    name,
    places,
    includeReturn,
    origin: 'user',
  };
}

/**
 * The rows between the chosen places in order, and back to the start when asked. A row
 * that was already there keeps its kilometres, also a correction; a new row gets the
 * distance that is known for it, or none.
 */
export function legsForPlaces(
  places: string[],
  includeReturn: boolean,
  previous: RouteLegDraft[],
  distance: DistanceLookup,
): RouteLegDraft[] {
  const chosen: string[] = [];
  for (const place of places) {
    if (place.trim()) {
      chosen.push(place.trim());
    }
  }
  const pairs: { from: string; to: string }[] = [];
  for (let index = 1; index < chosen.length; index += 1) {
    pairs.push({ from: chosen[index - 1], to: chosen[index] });
  }
  const last = chosen.length - 1;
  if (includeReturn && chosen.length >= 2 && chosen[last] !== chosen[0]) {
    pairs.push({ from: chosen[last], to: chosen[0] });
  }

  const legs: RouteLegDraft[] = [];
  for (let index = 0; index < pairs.length; index += 1) {
    const pair = pairs[index];
    let same: RouteLegDraft | null = null;
    for (const leg of previous) {
      if (same === null && leg.from === pair.from && leg.to === pair.to) {
        same = leg;
      }
    }
    let key = 0;
    if (index < previous.length) {
      key = previous[index].key;
    } else {
      key = createRouteLeg().key;
    }
    let km = kmInput(distance(pair.from, pair.to));
    if (same) {
      km = same.distance;
    }
    legs.push({ key, from: pair.from, to: pair.to, distance: km });
  }
  return legs;
}

/** The id of a place menu of a manual route, by its position. */
export function placeFieldId(prefix: string, index: number): string {
  return `${prefix}-place-${index}`;
}

/** A manual route with any place besides the start needs every place it shows. */
export function placeErrors(selection: RouteSelection, prefix: string): FieldErrors {
  const errors: FieldErrors = {};
  if (selection.kind !== 'manual') {
    return errors;
  }
  let hasOtherPlace = false;
  for (let index = 1; index < selection.places.length; index += 1) {
    if (selection.places[index].trim()) {
      hasOtherPlace = true;
    }
  }
  if (!hasOtherPlace) {
    return errors;
  }
  const last = selection.places.length - 1;
  for (let index = 0; index < selection.places.length; index += 1) {
    if (!selection.places[index].trim()) {
      let message = 'Valitse välikohde.';
      if (index === 0) {
        message = 'Valitse lähtöpaikka.';
      } else if (index === last) {
        message = 'Valitse määränpää.';
      }
      errors[placeFieldId(prefix, index)] = message;
    }
  }
  return errors;
}

/** The value of the route menu for a selection: a saved route, the manual route, or none. */
export function routeChoiceValue(selection: RouteSelection): string {
  if (selection.kind === 'manual') {
    return MANUAL_CHOICE;
  }
  if (selection.routeId) {
    return `${selection.kind}:${selection.routeId}`;
  }
  return '';
}

/**
 * The places a manual route can use, each once: home, the clients by name, the saved
 * errand places by the user's own names, and any other place the route already has.
 */
export function placeNamesFor(clients: ClientOption[], errandPlaces: string[], selection: RouteSelection): string[] {
  const names: string[] = [HOME_PLACE];
  const candidates: string[] = [];
  for (const client of clients) {
    candidates.push(client.name);
  }
  for (const place of errandPlaces) {
    candidates.push(place);
  }
  for (const place of selection.places) {
    candidates.push(place);
  }
  for (const leg of selection.legs) {
    candidates.push(leg.from);
    candidates.push(leg.to);
  }
  for (const candidate of candidates) {
    const name = candidate.trim();
    if (name && !names.includes(name)) {
      names.push(name);
    }
  }
  return names;
}

/** The home visit first, then the other routes in the order the service gave them. */
export function defaultRoutesFirst(routes: SavedRoute[]): SavedRoute[] {
  const ordered: SavedRoute[] = [];
  for (const route of routes) {
    if (route.isDefault) {
      ordered.push(route);
    }
  }
  for (const route of routes) {
    if (!route.isDefault) {
      ordered.push(route);
    }
  }
  return ordered;
}

/**
 * The route offered before the user chooses one: first the route the user chose when the
 * visit was planned, then the home visit of the client. Null when there is neither. An
 * offered route is never recorded until the user confirms it.
 */
export function automaticRoute(
  planned: PlannedRoute | null,
  clientRoutes: SavedRoute[],
  ownRoutes: SavedRoute[] | null,
): RouteSelection | null {
  if (planned) {
    let saved: SavedRoute | null = null;
    if (planned.kind === 'client') {
      saved = findSavedRoute(clientRoutes, planned.routeId);
    } else if (planned.kind === 'own') {
      saved = findSavedRoute(ownRoutes, planned.routeId);
    }
    if (saved) {
      return { ...createEmptyRouteSelection(), kind: saved.kind, routeId: saved.id, origin: 'planned' };
    }
    if (planned.legs.length > 0) {
      return { ...copiedRoute(planned.name, planned.routeId, planned.legs), origin: 'planned' };
    }
  }
  for (const route of clientRoutes) {
    if (route.isDefault) {
      return { ...createEmptyRouteSelection(), kind: 'client', routeId: route.id, origin: 'auto' };
    }
  }
  return null;
}

/** A copy of the chosen route to keep with a planned visit, or null when none is chosen. */
export function toPlannedRoute(
  selection: RouteSelection,
  clientRoutes: SavedRoute[] | null,
  ownRoutes: SavedRoute[] | null,
): PlannedRoute | null {
  if (selection.kind === 'manual') {
    const legs: SavedRouteLeg[] = [];
    for (const leg of filledLegs(selection.legs)) {
      let distance: string | null = null;
      const cents = decimalInCents(leg.distance);
      if (leg.distance.trim() && cents !== null) {
        distance = centsToDecimal(cents);
      }
      legs.push({ from: leg.from.trim(), to: leg.to.trim(), distanceKm: distance });
    }
    if (legs.length === 0) {
      return null;
    }
    return { kind: 'manual', routeId: selection.routeId, name: selection.name, legs };
  }
  const saved = chosenSavedRoute(selection, clientRoutes, ownRoutes);
  if (!saved) {
    return null;
  }
  const legs: SavedRouteLeg[] = [];
  for (const leg of saved.legs) {
    legs.push({ ...leg });
  }
  return { kind: saved.kind, routeId: saved.id, name: routeTitle(saved), legs };
}

/** The rows of a trip request, so that a trip that failed can be checked and sent again. */
export function requestToLegDrafts(trip: VisitTripRequest): RouteLegDraft[] {
  const rows: RouteLegDraft[] = [];
  for (const leg of trip.legs) {
    const row = createRouteLeg(leg.start_location);
    row.to = leg.destination;
    row.distance = kmInput(leg.distance_km);
    rows.push(row);
  }
  return rows;
}
