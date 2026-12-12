// Rules of the route register: the addresses, the lists, the search and the route and place forms.
import type { ErrandPlace, FieldErrors, RouteLegDraft, SavedPlace, SavedRoute, SavedRouteLeg } from '../../types/visit';
import { characterCount, compareNames, hasNullCharacter, matchesSearch, parseRecordId } from '../directory/directoryRules';
import { legFieldId } from '../visits/completionRules';
import { copiedRoute, describeTotal, formatKm, legsForPlaces, placeFieldId, placesOf, totalOfSavedLegs } from '../visits/routeRules';
import type { DistanceLookup } from '../visits/routeRules';
import { HOME_PLACE, MAXIMUM_LOCATION_LENGTH, centsToDecimal, decimalInCents } from '../visits/visitRules';
import type { RouteClient, PlaceRequest, RouteRequest } from './routeGateway';

export const ROUTES_BASE = '/reitit';

/** The name of the home visit of every client. It is reserved for it. */
export const HOME_ROUTE_NAME = 'Kotikäynti';

const MAXIMUM_KEY_LENGTH = 40;
const MAXIMUM_TOTAL_CENTS = 99999999;
const MAXIMUM_DESCRIPTION_LENGTH = 1000;

export type RoutesTab = 'client' | 'own' | 'places';

/**
 * browse: the list of a tab; client: the routes of one client; route: one route; new-route and
 * edit-route: the route form; place, new-place and edit-place likewise for an errand place.
 */
export type RoutesMode =
  | 'browse'
  | 'client'
  | 'route'
  | 'new-route'
  | 'edit-route'
  | 'place'
  | 'new-place'
  | 'edit-place'
  | 'missing';

export interface RoutesLocation {
  tab: RoutesTab;
  mode: RoutesMode;
  clientId: number | null;
  /** The route or the place of the address, or empty. */
  recordId: string;
  /** The kind of a new route. */
  newKind: 'client' | 'own';
  /** The client a new client route starts with, or null. */
  newClientId: number | null;
}

/** True for an id of a route or a place: lowercase letters, digits and hyphens only. */
export function isRecordKey(value: string | undefined): boolean {
  if (!value || value.length > MAXIMUM_KEY_LENGTH) {
    return false;
  }
  for (const character of value) {
    const isLetter = character >= 'a' && character <= 'z';
    const isDigit = character >= '0' && character <= '9';
    if (!isLetter && !isDigit && character !== '-') {
      return false;
    }
  }
  return true;
}

function location(tab: RoutesTab, mode: RoutesMode): RoutesLocation {
  return { tab, mode, clientId: null, recordId: '', newKind: 'client', newClientId: null };
}

/**
 * Reads the part of the address after /reitit and its query, for example 'omat', 'asiakas/6',
 * 'reitti/client-6/muokkaa', 'uusi' with ?tyyppi=oma, or 'kohteet/saved-1'. Only ids are read
 * from the address; anything else is missing.
 */
export function parseRoutesPath(rest: string | undefined, search: string): RoutesLocation {
  let path = '';
  if (rest) {
    path = rest;
  }
  while (path.endsWith('/')) {
    path = path.slice(0, -1);
  }
  const parts = path.split('/');
  if (path === '') {
    return location('client', 'browse');
  }
  if (path === 'omat') {
    return location('own', 'browse');
  }
  if (parts[0] === 'kohteet') {
    if (parts.length === 1) {
      return location('places', 'browse');
    }
    if (parts.length === 2 && parts[1] === 'uusi') {
      return location('places', 'new-place');
    }
    if (!isRecordKey(parts[1]) || parts.length > 3) {
      return location('places', 'missing');
    }
    if (parts.length === 2) {
      return { ...location('places', 'place'), recordId: parts[1] };
    }
    if (parts[2] === 'muokkaa') {
      return { ...location('places', 'edit-place'), recordId: parts[1] };
    }
    return location('places', 'missing');
  }
  if (parts[0] === 'asiakas' && parts.length === 2) {
    const clientId = parseRecordId(parts[1]);
    if (clientId === null) {
      return location('client', 'missing');
    }
    return { ...location('client', 'client'), clientId };
  }
  if (parts[0] === 'reitti' && isRecordKey(parts[1])) {
    if (parts.length === 2) {
      return { ...location('client', 'route'), recordId: parts[1] };
    }
    if (parts.length === 3 && parts[2] === 'muokkaa') {
      return { ...location('client', 'edit-route'), recordId: parts[1] };
    }
  }
  if (path === 'uusi') {
    const query = new URLSearchParams(search);
    if (query.get('tyyppi') === 'oma') {
      return { ...location('own', 'new-route'), newKind: 'own' };
    }
    const found = { ...location('client', 'new-route'), newKind: 'client' as const };
    const clientText = query.get('asiakas');
    if (clientText !== null) {
      found.newClientId = parseRecordId(clientText);
    }
    return found;
  }
  return location('client', 'missing');
}

export function tabPath(tab: RoutesTab): string {
  if (tab === 'own') {
    return `${ROUTES_BASE}/omat`;
  }
  if (tab === 'places') {
    return `${ROUTES_BASE}/kohteet`;
  }
  return ROUTES_BASE;
}

export function routePath(routeId: string): string {
  return `${ROUTES_BASE}/reitti/${routeId}`;
}

export function clientPath(clientId: number): string {
  return `${ROUTES_BASE}/asiakas/${clientId}`;
}

export function placePath(placeId: string): string {
  return `${ROUTES_BASE}/kohteet/${placeId}`;
}

export function newRoutePath(kind: 'client' | 'own', clientId: number | null): string {
  if (kind === 'own') {
    return `${ROUTES_BASE}/uusi?tyyppi=oma`;
  }
  if (clientId === null) {
    return `${ROUTES_BASE}/uusi?tyyppi=asiakas`;
  }
  return `${ROUTES_BASE}/uusi?tyyppi=asiakas&asiakas=${clientId}`;
}

/** The places of a route as one line, for example Koti – Hilma Esimerkki – Koti. */
export function routeChain(legs: SavedRouteLeg[]): string {
  return placesOf(legs).join(' – ');
}

/** A saved distance for reading, for example 4,5 km, or a dash when it is not known. */
export function legKm(distance: string | null): string {
  if (distance === null) {
    return '–';
  }
  const cents = decimalInCents(distance);
  if (cents === null) {
    return '–';
  }
  return formatKm(cents);
}

/** The length of a saved route, for example 13,5 km. */
export function routeTotal(route: SavedRoute): string {
  return describeTotal(totalOfSavedLegs(route.legs));
}

/** The number of places a route goes to after its start. */
export function destinationCount(legs: SavedRouteLeg[]): number {
  return legs.length;
}

/** The name of a copy, for example Kopio – Hilman lähikauppa. */
export function copyName(name: string): string {
  return `Kopio – ${name}`;
}

/** For example 1 reitti or 3 reittiä. */
export function routeCountText(count: number): string {
  if (count === 1) {
    return '1 reitti';
  }
  return `${count} reittiä`;
}

/** The routes of a client, the home visit first. */
export function routesOfClient(routes: SavedRoute[], clientId: number): SavedRoute[] {
  const found: SavedRoute[] = [];
  for (const route of routes) {
    if (route.clientId === clientId && route.isDefault) {
      found.push(route);
    }
  }
  for (const route of routes) {
    if (route.clientId === clientId && !route.isDefault) {
      found.push(route);
    }
  }
  return found;
}

export function findRoute(routes: SavedRoute[], routeId: string): SavedRoute | null {
  for (const route of routes) {
    if (route.id === routeId) {
      return route;
    }
  }
  return null;
}

export function findPlace(places: SavedPlace[], placeId: string): SavedPlace | null {
  for (const place of places) {
    if (place.id === placeId) {
      return place;
    }
  }
  return null;
}

export function findRouteClient(clients: RouteClient[], clientId: number | null): RouteClient | null {
  if (clientId === null) {
    return null;
  }
  for (const client of clients) {
    if (client.id === clientId) {
      return client;
    }
  }
  return null;
}

/** The clients in name order whose name or one of whose route names matches the search. */
export function filterRouteClients(clients: RouteClient[], routes: SavedRoute[], query: string): RouteClient[] {
  const sorted = [...clients];
  sorted.sort(compareClients);
  const found: RouteClient[] = [];
  for (const client of sorted) {
    const texts: string[] = [client.name];
    for (const route of routesOfClient(routes, client.id)) {
      texts.push(route.name);
    }
    if (matchesSearch(texts, query)) {
      found.push(client);
    }
  }
  return found;
}

function compareClients(first: RouteClient, second: RouteClient): number {
  return compareNames(first.name, second.name);
}

function compareRoutes(first: SavedRoute, second: SavedRoute): number {
  return compareNames(first.name, second.name);
}

function comparePlaces(first: SavedPlace, second: SavedPlace): number {
  return compareNames(first.alias, second.alias);
}

/** Routes in name order whose name or one of whose places matches the search. */
export function filterRouteList(routes: SavedRoute[], query: string): SavedRoute[] {
  const sorted = [...routes];
  sorted.sort(compareRoutes);
  const found: SavedRoute[] = [];
  for (const route of sorted) {
    const texts: string[] = [route.name];
    for (const place of placesOf(route.legs)) {
      texts.push(place);
    }
    if (matchesSearch(texts, query)) {
      found.push(route);
    }
  }
  return found;
}

/** Places in alias order whose alias, official name, address or client matches the search. */
export function filterPlaces(places: SavedPlace[], clients: RouteClient[], query: string): SavedPlace[] {
  const sorted = [...places];
  sorted.sort(comparePlaces);
  const found: SavedPlace[] = [];
  for (const place of sorted) {
    let clientText = '';
    const client = findRouteClient(clients, place.clientId);
    if (client) {
      clientText = client.name;
    }
    if (matchesSearch([place.alias, place.officialName, place.address, clientText], query)) {
      found.push(place);
    }
  }
  return found;
}

/** The name of a route with its client, for example Hilman lähikauppa (Hilma Esimerkki). */
export function routeLabel(route: SavedRoute, clients: RouteClient[]): string {
  if (route.kind !== 'client' || route.clientId === undefined) {
    return route.name;
  }
  const client = findRouteClient(clients, route.clientId);
  if (!client) {
    return route.name;
  }
  return `${route.name} (${client.name})`;
}

/** The saved routes that pass a place by its own name. */
export function routesUsingPlace(alias: string, routes: SavedRoute[]): SavedRoute[] {
  const found: SavedRoute[] = [];
  for (const route of routes) {
    let uses = false;
    for (const leg of route.legs) {
      if (leg.from === alias || leg.to === alias) {
        uses = true;
      }
    }
    if (uses) {
      found.push(route);
    }
  }
  return found;
}

export interface PlaceChoice {
  value: string;
  label: string;
  /** A short second line, for example the official name of a place. */
  detail: string;
}

/**
 * The places a route can use, each once: home, the clients by name and the saved places by the
 * user's own names, never by their long addresses. Places a route already has stay available.
 */
export function routePlaceChoices(clients: RouteClient[], places: SavedPlace[], current: string[]): PlaceChoice[] {
  const choices: PlaceChoice[] = [{ value: HOME_PLACE, label: HOME_PLACE, detail: '' }];
  const taken: string[] = [HOME_PLACE];
  for (const client of clients) {
    if (!taken.includes(client.name)) {
      taken.push(client.name);
      choices.push({ value: client.name, label: client.name, detail: 'Asiakas' });
    }
  }
  for (const place of places) {
    if (!taken.includes(place.alias)) {
      taken.push(place.alias);
      choices.push({ value: place.alias, label: place.alias, detail: place.officialName });
    }
  }
  for (const name of current) {
    const trimmed = name.trim();
    if (trimmed && !taken.includes(trimmed)) {
      taken.push(trimmed);
      choices.push({ value: trimmed, label: trimmed, detail: '' });
    }
  }
  return choices;
}

/** The route form: a client or own route by its places in order and the legs between them. */
export interface RouteDraft {
  kind: 'client' | 'own';
  clientId: number | null;
  name: string;
  description: string;
  /** The start, every stop and the destination. An empty name is a place not chosen yet. */
  places: string[];
  includeReturn: boolean;
  legs: RouteLegDraft[];
}

export const ROUTE_PREFIX = 'route';
export const ROUTE_LEG_PREFIX = 'route-leg';
export const routeFieldIds = {
  name: 'route-name',
  description: 'route-description',
  client: 'route-client',
  places: 'route-places',
};

/** The places and the legs of a saved route as an editable copy; a route that ends at its start returns. */
export function draftFromRoute(route: SavedRoute): RouteDraft {
  const copy = copiedRoute(route.name, route.id, route.legs);
  let clientId: number | null = null;
  if (route.clientId !== undefined) {
    clientId = route.clientId;
  }
  let description = '';
  if (route.description) {
    description = route.description;
  }
  return {
    kind: route.kind,
    clientId,
    name: route.name,
    description,
    places: copy.places,
    includeReturn: copy.includeReturn,
    legs: copy.legs,
  };
}

/** A new route starts at home; a client route goes to the client and back by default. */
export function newRouteDraft(kind: 'client' | 'own', client: RouteClient | null, distance: DistanceLookup): RouteDraft {
  let destination = '';
  if (kind === 'client' && client) {
    destination = client.name;
  }
  let clientId: number | null = null;
  if (client) {
    clientId = client.id;
  }
  const draft: RouteDraft = {
    kind,
    clientId,
    name: '',
    description: '',
    places: [HOME_PLACE, destination],
    includeReturn: true,
    legs: [],
  };
  return withPlaces(draft, draft.places, true, distance);
}

/**
 * The draft with new places: the legs between them in order, and back to the start when asked.
 * A leg that was already there keeps its kilometres, also a typed correction; a new leg gets the
 * example distance, or none. The way out and the way back are separate legs.
 */
export function withPlaces(draft: RouteDraft, places: string[], includeReturn: boolean, distance: DistanceLookup): RouteDraft {
  const legs = legsForPlaces(places, includeReturn, draft.legs, distance);
  return { ...draft, places, includeReturn, legs };
}

/** The places with the stop at the index moved one step up (-1) or down (+1) among the stops. */
export function moveStop(places: string[], index: number, offset: number): string[] {
  const target = index + offset;
  const moved = [...places];
  if (index < 1 || index > places.length - 2 || target < 1 || target > places.length - 2) {
    return moved;
  }
  moved[index] = places[target];
  moved[target] = places[index];
  return moved;
}

/** The places with an empty stop added just before the destination. */
export function addStop(places: string[]): string[] {
  const added = [...places];
  added.splice(places.length - 1, 0, '');
  return added;
}

/** The places without the stop at the index. The start and the destination stay. */
export function removeStop(places: string[], index: number): string[] {
  const remaining: string[] = [];
  for (let position = 0; position < places.length; position += 1) {
    const isStop = position > 0 && position < places.length - 1;
    if (position !== index || !isStop) {
      remaining.push(places[position]);
    }
  }
  return remaining;
}

/** Another client replaces the previous one wherever the route went to the previous client. */
export function replaceClientPlace(places: string[], previous: string, next: string): string[] {
  const replaced: string[] = [];
  for (const place of places) {
    if (previous && place === previous) {
      replaced.push(next);
    } else {
      replaced.push(place);
    }
  }
  return replaced;
}

function checkName(value: string, emptyMessage: string): string {
  const trimmed = value.trim();
  if (!trimmed) {
    return emptyMessage;
  }
  if (characterCount(trimmed) > MAXIMUM_LOCATION_LENGTH) {
    return 'Nimi voi olla enintään 255 merkkiä.';
  }
  if (hasNullCharacter(trimmed)) {
    return 'Nimessä on merkki, jota ei voi tallentaa.';
  }
  return '';
}

function checkDescription(value: string): string {
  const trimmed = value.trim();
  if (characterCount(trimmed) > MAXIMUM_DESCRIPTION_LENGTH) {
    return `Kuvaus voi olla enintään ${MAXIMUM_DESCRIPTION_LENGTH} merkkiä.`;
  }
  if (hasNullCharacter(trimmed)) {
    return 'Kuvauksessa on merkki, jota ei voi tallentaa.';
  }
  return '';
}

function placeMessage(index: number, count: number): string {
  if (index === 0) {
    return 'Valitse lähtöpaikka.';
  }
  if (index === count - 1) {
    return 'Valitse määränpää.';
  }
  return 'Valitse välikohde.';
}

/** The ids of the route form in the order they are shown, for moving focus to the first error. */
export function routeFieldOrder(draft: RouteDraft): string[] {
  const ids: string[] = [routeFieldIds.client, routeFieldIds.name, routeFieldIds.description];
  for (let index = 0; index < draft.places.length; index += 1) {
    ids.push(placeFieldId(ROUTE_PREFIX, index));
  }
  for (const leg of draft.legs) {
    ids.push(legFieldId(ROUTE_LEG_PREFIX, leg.key, 'distance'));
  }
  return ids;
}

export interface RouteBuildResult {
  errors: FieldErrors;
  request: RouteRequest | null;
}

/**
 * Checks the route form. A route needs a name, a client when it is a client route, every place
 * it shows and kilometres that are numbers; an empty distance means unknown. The home visit keeps
 * its name and places, so only its kilometres are checked.
 */
export function buildRouteRequest(draft: RouteDraft, isHomeVisit: boolean): RouteBuildResult {
  const errors: FieldErrors = {};
  let name = draft.name.trim();
  if (isHomeVisit) {
    name = HOME_ROUTE_NAME;
  } else {
    const nameError = checkName(draft.name, 'Anna reitille nimi.');
    if (nameError) {
      errors[routeFieldIds.name] = nameError;
    } else if (draft.kind === 'client' && name.toLocaleLowerCase('fi-FI') === HOME_ROUTE_NAME.toLocaleLowerCase('fi-FI')) {
      errors[routeFieldIds.name] = 'Nimi Kotikäynti on varattu asiakkaan oletusreitille.';
    }
    if (draft.kind === 'client' && draft.clientId === null) {
      errors[routeFieldIds.client] = 'Valitse asiakas.';
    }
    const descriptionError = checkDescription(draft.description);
    if (descriptionError) {
      errors[routeFieldIds.description] = descriptionError;
    }
    for (let index = 0; index < draft.places.length; index += 1) {
      const place = draft.places[index].trim();
      const id = placeFieldId(ROUTE_PREFIX, index);
      if (!place) {
        errors[id] = placeMessage(index, draft.places.length);
      } else if (characterCount(place) > MAXIMUM_LOCATION_LENGTH || hasNullCharacter(place)) {
        errors[id] = 'Kohteen nimeä ei voi tallentaa.';
      } else if (index > 0 && place === draft.places[index - 1].trim()) {
        errors[id] = 'Peräkkäiset kohteet eivät voi olla samat.';
      }
    }
  }

  const legs: SavedRouteLeg[] = [];
  let totalCents = 0;
  let lastDistanceId = '';
  for (const leg of draft.legs) {
    const distanceId = legFieldId(ROUTE_LEG_PREFIX, leg.key, 'distance');
    let distanceKm: string | null = null;
    if (leg.distance.trim()) {
      const cents = decimalInCents(leg.distance);
      if (cents === null) {
        errors[distanceId] = 'Anna kilometrit numerona, esimerkiksi 4,8.';
      } else {
        distanceKm = centsToDecimal(cents);
        totalCents += cents;
        lastDistanceId = distanceId;
      }
    }
    legs.push({ from: leg.from.trim(), to: leg.to.trim(), distanceKm });
  }
  if (totalCents > MAXIMUM_TOTAL_CENTS) {
    errors[lastDistanceId] = 'Kilometrien yhteismäärä on liian suuri.';
  }
  if (legs.length === 0 && !errors[placeFieldId(ROUTE_PREFIX, draft.places.length - 1)]) {
    errors[placeFieldId(ROUTE_PREFIX, draft.places.length - 1)] = 'Valitse määränpää.';
  }

  if (Object.keys(errors).length > 0) {
    return { errors, request: null };
  }
  let clientId: number | null = null;
  if (draft.kind === 'client') {
    clientId = draft.clientId;
  }
  // The home visit has no description of its own.
  let description = '';
  if (!isHomeVisit) {
    description = draft.description.trim();
  }
  return { errors, request: { kind: draft.kind, clientId, name, description, legs } };
}

/** The place form. The found search result is kept so that the example distances know the place. */
export interface PlaceDraft {
  alias: string;
  officialName: string;
  address: string;
  clientId: number | null;
  found: ErrandPlace | null;
}

export const placeFieldIds = {
  alias: 'place-alias',
  officialName: 'place-official-name',
  address: 'place-address',
  client: 'place-client',
};

export const placeFieldOrder = [placeFieldIds.alias, placeFieldIds.officialName, placeFieldIds.address, placeFieldIds.client];

export function draftFromPlace(place: SavedPlace | null): PlaceDraft {
  if (!place) {
    return { alias: '', officialName: '', address: '', clientId: null, found: null };
  }
  return {
    alias: place.alias,
    officialName: place.officialName,
    address: place.address,
    clientId: place.clientId,
    found: null,
  };
}

/** True when another place already has the alias, ignoring case. */
export function isAliasTaken(places: SavedPlace[], alias: string, exceptId: string): boolean {
  const wanted = alias.trim().toLocaleLowerCase('fi-FI');
  for (const place of places) {
    if (place.id !== exceptId && place.alias.trim().toLocaleLowerCase('fi-FI') === wanted) {
      return true;
    }
  }
  return false;
}

function isReservedName(alias: string, reserved: string[]): boolean {
  const wanted = alias.trim().toLocaleLowerCase('fi-FI');
  if (wanted === HOME_PLACE.toLocaleLowerCase('fi-FI')) {
    return true;
  }
  for (const name of reserved) {
    if (name.trim().toLocaleLowerCase('fi-FI') === wanted) {
      return true;
    }
  }
  return false;
}

export interface PlaceBuildResult {
  errors: FieldErrors;
  request: PlaceRequest | null;
}

function checkOptional(value: string): string {
  if (characterCount(value.trim()) > MAXIMUM_LOCATION_LENGTH) {
    return 'Teksti voi olla enintään 255 merkkiä.';
  }
  if (hasNullCharacter(value)) {
    return 'Tekstissä on merkki, jota ei voi tallentaa.';
  }
  return '';
}

/**
 * Checks the place form: an own name is required and unique, also among home and the clients
 * (reserved), as the route menus list them all by name; the other fields are optional.
 */
export function buildPlaceRequest(
  draft: PlaceDraft,
  places: SavedPlace[],
  exceptId: string,
  reserved: string[],
): PlaceBuildResult {
  const errors: FieldErrors = {};
  const aliasError = checkName(draft.alias, 'Anna kohteelle oma nimi.');
  if (aliasError) {
    errors[placeFieldIds.alias] = aliasError;
  } else if (isReservedName(draft.alias, reserved) || isAliasTaken(places, draft.alias, exceptId)) {
    errors[placeFieldIds.alias] = 'Tällä nimellä on jo kohde. Anna toinen nimi.';
  }
  const officialError = checkOptional(draft.officialName);
  if (officialError) {
    errors[placeFieldIds.officialName] = officialError;
  }
  const addressError = checkOptional(draft.address);
  if (addressError) {
    errors[placeFieldIds.address] = addressError;
  }
  if (Object.keys(errors).length > 0) {
    return { errors, request: null };
  }
  return {
    errors,
    request: {
      alias: draft.alias.trim(),
      officialName: draft.officialName.trim(),
      address: draft.address.trim(),
      clientId: draft.clientId,
      found: draft.found,
    },
  };
}
