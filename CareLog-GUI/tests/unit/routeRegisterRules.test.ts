import { describe, expect, it } from 'vitest';
import {
  addStop,
  buildPlaceRequest,
  buildRouteRequest,
  copyName,
  destinationCount,
  draftFromPlace,
  draftFromRoute,
  filterPlaces,
  filterRouteClients,
  filterRouteList,
  isRecordKey,
  moveStop,
  newRouteDraft,
  parseRoutesPath,
  removeStop,
  replaceClientPlace,
  routeChain,
  routeCountText,
  routeFieldOrder,
  routeLabel,
  routePlaceChoices,
  routeTotal,
  routesOfClient,
  routesUsingPlace,
  withPlaces,
} from '../../src/features/routes/routeRegisterRules';
import { describeTotal, totalOfDraftLegs } from '../../src/features/visits/routeRules';
import type { RouteLegDraft, SavedPlace, SavedRoute } from '../../src/types/visit';

const exampleKm: Record<string, string> = {
  'Koti|Hilma Esimerkki': '4.50',
  'Hilma Esimerkki|Koti': '4.60',
  'Hilma Esimerkki|Hilman lähikauppa': '2.10',
  'Hilman lähikauppa|Hilma Esimerkki': '2.30',
  'Koti|Posti': '3.90',
  'Posti|Koti': '4.10',
  'Hilma Esimerkki|Posti': '1.00',
  'Posti|Hilma Esimerkki': '1.00',
  'Hilman lähikauppa|Posti': '1.50',
  'Posti|Hilman lähikauppa': '1.50',
};

/** A copy of the rows with the kilometres of one row typed anew. */
function withDistance(legs: RouteLegDraft[], index: number, value: string): RouteLegDraft[] {
  const changed: RouteLegDraft[] = [];
  for (let position = 0; position < legs.length; position += 1) {
    if (position === index) {
      changed.push({ ...legs[position], distance: value });
    } else {
      changed.push(legs[position]);
    }
  }
  return changed;
}

function distance(from: string, to: string): string | null {
  const km = exampleKm[`${from}|${to}`];
  if (km === undefined) {
    return null;
  }
  return km;
}

const hilma = { id: 6, name: 'Hilma Esimerkki' };
const clients = [{ id: 1, name: 'Esimerkkiasiakas 1' }, hilma];

const homeVisit: SavedRoute = {
  id: 'client-5',
  kind: 'client',
  name: 'Kotikäynti',
  isDefault: true,
  clientId: 6,
  legs: [
    { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50' },
    { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60' },
  ],
};

const shopRoute: SavedRoute = {
  id: 'client-6',
  kind: 'client',
  name: 'Hilman lähikauppa',
  isDefault: false,
  clientId: 6,
  legs: [
    { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.50' },
    { from: 'Hilma Esimerkki', to: 'Hilman lähikauppa', distanceKm: '2.10' },
    { from: 'Hilman lähikauppa', to: 'Hilma Esimerkki', distanceKm: '2.30' },
    { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.60' },
  ],
};

const postRoute: SavedRoute = {
  id: 'own-6',
  kind: 'own',
  name: 'Koti–Posti',
  isDefault: false,
  legs: [
    { from: 'Koti', to: 'Posti', distanceKm: '3.90' },
    { from: 'Posti', to: 'Koti', distanceKm: null },
  ],
};

const shop: SavedPlace = {
  id: 'saved-1',
  alias: 'Hilman lähikauppa',
  officialName: 'S-market Esimerkkilä',
  address: 'Kauppakuja 1, Esimerkkilä',
  clientId: 6,
};

const post: SavedPlace = { id: 'saved-6', alias: 'Posti', officialName: 'Esimerkkiposti', address: 'Postitie 8', clientId: null };

describe('route register addresses', () => {
  it('reads the tabs, records and forms from the address and accepts only ids', () => {
    expect(parseRoutesPath('', '')).toMatchObject({ tab: 'client', mode: 'browse' });
    expect(parseRoutesPath('omat', '')).toMatchObject({ tab: 'own', mode: 'browse' });
    expect(parseRoutesPath('kohteet/', '')).toMatchObject({ tab: 'places', mode: 'browse' });
    expect(parseRoutesPath('asiakas/6', '')).toMatchObject({ tab: 'client', mode: 'client', clientId: 6 });
    expect(parseRoutesPath('reitti/client-6', '')).toMatchObject({ mode: 'route', recordId: 'client-6' });
    expect(parseRoutesPath('reitti/own-3/muokkaa', '')).toMatchObject({ mode: 'edit-route', recordId: 'own-3' });
    expect(parseRoutesPath('uusi', '?tyyppi=asiakas&asiakas=6')).toMatchObject({
      mode: 'new-route',
      newKind: 'client',
      newClientId: 6,
    });
    expect(parseRoutesPath('uusi', '?tyyppi=oma')).toMatchObject({ tab: 'own', mode: 'new-route', newKind: 'own' });
    expect(parseRoutesPath('kohteet/uusi', '')).toMatchObject({ mode: 'new-place' });
    expect(parseRoutesPath('kohteet/saved-1/muokkaa', '')).toMatchObject({ mode: 'edit-place', recordId: 'saved-1' });
    expect(parseRoutesPath('asiakas/abc', '').mode).toBe('missing');
    expect(parseRoutesPath('reitti/<script>', '').mode).toBe('missing');
    expect(parseRoutesPath('kohteet/Saved 1', '').mode).toBe('missing');
    expect(parseRoutesPath('uusi', '?tyyppi=asiakas&asiakas=-1').newClientId).toBeNull();
    expect(isRecordKey('client-12')).toBe(true);
    expect(isRecordKey('a'.repeat(41))).toBe(false);
  });
});

describe('route rules', () => {
  it('shows the places as a chain, the number of places and the total of the legs', () => {
    expect(routeChain(shopRoute.legs)).toBe('Koti – Hilma Esimerkki – Hilman lähikauppa – Hilma Esimerkki – Koti');
    expect(destinationCount(shopRoute.legs)).toBe(4);
    expect(routeTotal(shopRoute)).toBe('13,5 km');
    expect(routeTotal(postRoute)).toBe('vähintään 3,9 km');
    expect(routeCountText(1)).toBe('1 reitti');
    expect(routeCountText(3)).toBe('3 reittiä');
  });

  it('names a copy and labels a client route with its client', () => {
    expect(copyName('Hilman lähikauppa')).toBe('Kopio – Hilman lähikauppa');
    expect(routeLabel(shopRoute, clients)).toBe('Hilman lähikauppa (Hilma Esimerkki)');
    expect(routeLabel(postRoute, clients)).toBe('Koti–Posti');
  });

  it('lists the home visit of a client first', () => {
    expect(routesOfClient([shopRoute, postRoute, homeVisit], 6).map((route) => route.id)).toEqual(['client-5', 'client-6']);
  });

  it('opens a saved route as places, a return and editable legs with the saved kilometres', () => {
    const draft = draftFromRoute(shopRoute);
    expect(draft.places).toEqual(['Koti', 'Hilma Esimerkki', 'Hilman lähikauppa', 'Hilma Esimerkki']);
    expect(draft.includeReturn).toBe(true);
    expect(draft.legs.map((leg) => leg.distance)).toEqual(['4,50', '2,10', '2,30', '4,60']);
    expect(draftFromRoute(homeVisit).places).toEqual(['Koti', 'Hilma Esimerkki']);
  });

  it('starts a client route from home to the client and back with example distances', () => {
    const draft = newRouteDraft('client', hilma, distance);
    expect(draft).toMatchObject({ kind: 'client', clientId: 6, places: ['Koti', 'Hilma Esimerkki'], includeReturn: true });
    expect(draft.legs.map((leg) => `${leg.from}>${leg.to}:${leg.distance}`)).toEqual([
      'Koti>Hilma Esimerkki:4,50',
      'Hilma Esimerkki>Koti:4,60',
    ]);
    const own = newRouteDraft('own', null, distance);
    expect(own.places).toEqual(['Koti', '']);
    expect(own.legs).toEqual([]);
  });

  it('keeps the way out and the way back as separate legs, also after a manual correction', () => {
    let draft = draftFromRoute(shopRoute);
    draft = { ...draft, legs: withDistance(draft.legs, 2, '9,9') };
    expect(draft.legs[1].distance).toBe('2,10');
    expect(describeTotal(totalOfDraftLegs(draft.legs))).toBe('21,1 km');
    // Turning the return off and on again keeps the typed kilometres of every remaining leg.
    draft = withPlaces(draft, draft.places, false, distance);
    expect(draft.legs).toHaveLength(3);
    expect(draft.legs[2].distance).toBe('9,9');
    draft = withPlaces(draft, draft.places, true, distance);
    expect(draft.legs).toHaveLength(4);
    expect(draft.legs[3].distance).toBe('4,60');
  });

  it('adds, moves and removes stops between the start and the destination', () => {
    const places = ['Koti', 'Hilma Esimerkki', 'Hilman lähikauppa', 'Posti'];
    expect(addStop(places)).toEqual(['Koti', 'Hilma Esimerkki', 'Hilman lähikauppa', '', 'Posti']);
    expect(moveStop(places, 2, -1)).toEqual(['Koti', 'Hilman lähikauppa', 'Hilma Esimerkki', 'Posti']);
    expect(moveStop(places, 1, 1)).toEqual(['Koti', 'Hilman lähikauppa', 'Hilma Esimerkki', 'Posti']);
    // The start and the destination never move.
    expect(moveStop(places, 1, -1)).toEqual(places);
    expect(moveStop(places, 2, 1)).toEqual(places);
    expect(removeStop(places, 1)).toEqual(['Koti', 'Hilman lähikauppa', 'Posti']);
    expect(removeStop(places, 0)).toEqual(places);
    expect(removeStop(places, 3)).toEqual(places);
  });

  it('recounts the legs after a stop is moved, keeping the kilometres of the legs that remain', () => {
    let draft = withPlaces(newRouteDraft('own', null, distance), ['Koti', 'Hilma Esimerkki', 'Hilman lähikauppa', 'Posti'], true, distance);
    expect(draft.legs.map((leg) => leg.distance)).toEqual(['4,50', '2,10', '1,50', '4,10']);
    draft = withPlaces(draft, moveStop(draft.places, 2, -1), true, distance);
    expect(draft.legs.map((leg) => `${leg.from}>${leg.to}`)).toEqual([
      'Koti>Hilman lähikauppa',
      'Hilman lähikauppa>Hilma Esimerkki',
      'Hilma Esimerkki>Posti',
      'Posti>Koti',
    ]);
    expect(draft.legs.map((leg) => leg.distance)).toEqual(['', '2,30', '1,00', '4,10']);
  });

  it('replaces the previous client in the places when another client is chosen', () => {
    expect(replaceClientPlace(['Koti', 'Esimerkkiasiakas 1', 'Posti'], 'Esimerkkiasiakas 1', 'Hilma Esimerkki')).toEqual([
      'Koti',
      'Hilma Esimerkki',
      'Posti',
    ]);
  });

  it('offers home, the clients and the places by their own names, each once', () => {
    const choices = routePlaceChoices(clients, [shop, post], ['Koti', 'Vanha kohde']);
    expect(choices.map((choice) => choice.label)).toEqual([
      'Koti',
      'Esimerkkiasiakas 1',
      'Hilma Esimerkki',
      'Hilman lähikauppa',
      'Posti',
      'Vanha kohde',
    ]);
    expect(choices[3].detail).toBe('S-market Esimerkkilä');
    expect(choices.map((choice) => choice.label)).not.toContain('Kauppakuja 1, Esimerkkilä');
  });
});

describe('route form', () => {
  it('needs a name, a client, every place and numeric kilometres, and reserves Kotikäynti', () => {
    const draft = { ...newRouteDraft('client', null, distance), name: ' ' };
    let result = buildRouteRequest(draft, false);
    expect(result.request).toBeNull();
    expect(result.errors).toMatchObject({
      'route-name': 'Anna reitille nimi.',
      'route-client': 'Valitse asiakas.',
      'route-place-1': 'Valitse määränpää.',
    });

    const named = withPlaces({ ...draft, name: 'kotikäynti', clientId: 6 }, ['Koti', 'Hilma Esimerkki'], true, distance);
    result = buildRouteRequest(named, false);
    expect(result.errors['route-name']).toBe('Nimi Kotikäynti on varattu asiakkaan oletusreitille.');

    const wrongKm = { ...named, name: 'Testireitti' };
    wrongKm.legs = withDistance(wrongKm.legs, 0, '4,5x');
    result = buildRouteRequest(wrongKm, false);
    expect(Object.values(result.errors)).toEqual(['Anna kilometrit numerona, esimerkiksi 4,8.']);

    const same = withPlaces({ ...named, name: 'Testireitti' }, ['Koti', 'Koti'], true, distance);
    expect(buildRouteRequest(same, false).errors['route-place-1']).toBe('Peräkkäiset kohteet eivät voi olla samat.');
  });

  it('builds the legs of a valid route; an empty distance is unknown', () => {
    const draft = withPlaces({ ...newRouteDraft('own', null, distance), name: ' Koti–Posti ' }, ['Koti', 'Posti'], true, distance);
    draft.legs[1] = { ...draft.legs[1], distance: '' };
    const result = buildRouteRequest(draft, false);
    expect(result.request).toEqual({
      kind: 'own',
      clientId: null,
      name: 'Koti–Posti',
      description: '',
      legs: [
        { from: 'Koti', to: 'Posti', distanceKm: '3.90' },
        { from: 'Posti', to: 'Koti', distanceKm: null },
      ],
    });
  });

  it('trims an optional description and refuses one that is too long or has a null character', () => {
    const draft = withPlaces({ ...newRouteDraft('own', null, distance), name: 'Koti–Posti' }, ['Koti', 'Posti'], true, distance);
    expect(buildRouteRequest({ ...draft, description: '  Postin kautta kotiin.  ' }, false).request?.description).toBe(
      'Postin kautta kotiin.',
    );
    const longest = buildRouteRequest({ ...draft, description: 'ä'.repeat(1000) }, false);
    expect(longest.errors).toEqual({});
    const tooLong = buildRouteRequest({ ...draft, description: 'ä'.repeat(1001) }, false);
    expect(tooLong.request).toBeNull();
    expect(tooLong.errors['route-description']).toBe('Kuvaus voi olla enintään 1000 merkkiä.');
    const nullCharacter = buildRouteRequest({ ...draft, description: 'a\u0000b' }, false);
    expect(nullCharacter.errors['route-description']).toBe('Kuvauksessa on merkki, jota ei voi tallentaa.');
    expect(routeFieldOrder(draft).indexOf('route-description')).toBe(routeFieldOrder(draft).indexOf('route-name') + 1);
  });

  it('keeps the name and places of the home visit and checks only its kilometres', () => {
    const draft = { ...draftFromRoute(homeVisit), name: 'Muutettu', description: 'Ei tallennu' };
    draft.legs = withDistance(draft.legs, 1, '5');
    const result = buildRouteRequest(draft, true);
    expect(result.request).toMatchObject({ name: 'Kotikäynti', clientId: 6, description: '' });
    expect(result.request?.legs.map((leg) => leg.distanceKm)).toEqual(['4.50', '5.00']);
  });
});

describe('places', () => {
  it('needs an own name that no other place, client or home has', () => {
    const empty = buildPlaceRequest(draftFromPlace(null), [shop, post], '', ['Hilma Esimerkki']);
    expect(empty.errors['place-alias']).toBe('Anna kohteelle oma nimi.');
    const taken = buildPlaceRequest({ ...draftFromPlace(null), alias: 'posti' }, [shop, post], '', []);
    expect(taken.errors['place-alias']).toBe('Tällä nimellä on jo kohde. Anna toinen nimi.');
    const client = buildPlaceRequest({ ...draftFromPlace(null), alias: 'Hilma Esimerkki' }, [shop, post], '', ['Hilma Esimerkki']);
    expect(client.errors['place-alias']).toBeDefined();
    const home = buildPlaceRequest({ ...draftFromPlace(null), alias: 'koti' }, [], '', []);
    expect(home.errors['place-alias']).toBeDefined();
    // The place itself keeps its name when it is edited.
    const same = buildPlaceRequest(draftFromPlace(post), [shop, post], 'saved-6', []);
    expect(same.request).toEqual({ alias: 'Posti', officialName: 'Esimerkkiposti', address: 'Postitie 8', clientId: null, found: null });
  });

  it('lists the routes that pass a place by its own name', () => {
    expect(routesUsingPlace('Hilman lähikauppa', [homeVisit, shopRoute, postRoute]).map((route) => route.id)).toEqual(['client-6']);
    expect(routesUsingPlace('Posti', [homeVisit, shopRoute, postRoute]).map((route) => route.id)).toEqual(['own-6']);
  });
});

describe('search', () => {
  it('finds clients by their name or the names of their routes', () => {
    const routes = [homeVisit, shopRoute];
    expect(filterRouteClients(clients, routes, '').map((client) => client.id)).toEqual([1, 6]);
    expect(filterRouteClients(clients, routes, 'lähikauppa').map((client) => client.id)).toEqual([6]);
    expect(filterRouteClients(clients, routes, 'ESIMERKKIASIAKAS').map((client) => client.id)).toEqual([1]);
  });

  it('finds own routes by name or place and places by alias, official name, address or client', () => {
    expect(filterRouteList([postRoute], 'posti')).toHaveLength(1);
    expect(filterRouteList([postRoute], 'pankki')).toHaveLength(0);
    expect(filterPlaces([shop, post], clients, 's-market').map((place) => place.id)).toEqual(['saved-1']);
    expect(filterPlaces([shop, post], clients, 'postitie').map((place) => place.id)).toEqual(['saved-6']);
    expect(filterPlaces([shop, post], clients, 'hilma').map((place) => place.id)).toEqual(['saved-1']);
  });
});
