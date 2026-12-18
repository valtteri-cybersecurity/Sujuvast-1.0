import { describe, expect, it } from 'vitest';
import {
  buildManualCompletion,
  calculateManualMinutes,
  clientDefaults,
  createEmptyManualDraft,
  findSamePlannedVisit,
  manualDefaultEnd,
} from '../../src/features/visits/manualRules';
import {
  automaticRoute,
  copiedRoute,
  defaultRoutesFirst,
  describeTotal,
  formatKm,
  legsForPlaces,
  placeErrors,
  placeNamesFor,
  routeChoiceValue,
  routeDetail,
  selectedTripLegs,
  toPlannedRoute,
  totalOfSavedLegs,
} from '../../src/features/visits/routeRules';
import { createEmptyRouteSelection, createRouteLeg, hasUserRoute } from '../../src/features/visits/visitRules';
import type {
  ManualCompletionDraft,
  PlannedVisitSummary,
  RouteLegDraft,
  SavedRoute,
  ServiceOption,
} from '../../src/types/visit';

// 12:30 on Tuesday 8 December 2026 in Helsinki.
const now = new Date('2026-12-08T10:30:00Z');

const shopRoute: SavedRoute = {
  id: 'client-1',
  kind: 'client',
  name: 'Testikauppa',
  isDefault: true,
  legs: [
    { from: 'Koti', to: 'Testiasiakas', distanceKm: '5.20' },
    { from: 'Testiasiakas', to: 'Kauppa', distanceKm: '1.40' },
    { from: 'Kauppa', to: 'Testiasiakas', distanceKm: '1.60' },
    { from: 'Testiasiakas', to: 'Koti', distanceKm: '5.40' },
  ],
};
const otherRoute: SavedRoute = {
  id: 'client-2',
  kind: 'client',
  name: '',
  isDefault: false,
  legs: [{ from: 'Koti', to: 'Testiasiakas', distanceKm: null }],
};
const ownRoute: SavedRoute = {
  id: 'own-1',
  kind: 'own',
  name: 'Kierros',
  isDefault: false,
  clientIds: [1, 2],
  legs: [{ from: 'Koti', to: 'Toimisto', distanceKm: '12.00' }],
};

// Example distances between test places; any other pair is not known.
function testDistance(from: string, to: string): string | null {
  if (from === 'Koti' && to === 'Testiasiakas') {
    return '5.20';
  }
  if (from === 'Testiasiakas' && to === 'Apteekki') {
    return '3.10';
  }
  if (from === 'Apteekki' && to === 'Koti') {
    return '8.00';
  }
  return null;
}

function rowsOf(legs: RouteLegDraft[]): string[][] {
  const rows: string[][] = [];
  for (const row of legs) {
    rows.push([row.from, row.to, row.distance]);
  }
  return rows;
}

function leg(from: string, to: string, distance = ''): RouteLegDraft {
  return { ...createRouteLeg(from), to, distance };
}

describe('route rules', () => {
  it('counts the total of a saved route', () => {
    expect(describeTotal(totalOfSavedLegs(shopRoute.legs))).toBe('13,6 km');
    expect(formatKm(1700)).toBe('17 km');
    expect(formatKm(1705)).toBe('17,05 km');
    // A leg without a known distance makes the total partial.
    expect(describeTotal(totalOfSavedLegs(otherRoute.legs))).toBe('km ei tiedossa');
    expect(describeTotal(totalOfSavedLegs([...shopRoute.legs, ...otherRoute.legs]))).toBe('vähintään 13,6 km');
  });

  it('lists the home visit first, whatever the order from the service', () => {
    const home = { ...shopRoute, id: 'client-3', name: 'Kotikäynti', isDefault: true };
    const shop = { ...shopRoute, isDefault: false };
    const ordered = defaultRoutesFirst([shop, otherRoute, home]);
    expect(ordered[0].id).toBe('client-3');
    expect(ordered[1].id).toBe('client-1');
    expect(ordered[2].id).toBe('client-2');
  });

  it('names the chosen route in one short line', () => {
    const chosen = { ...createEmptyRouteSelection(), routeId: 'client-1' };
    expect(routeDetail(chosen, [shopRoute], null)).toBe('Testikauppa · 13,6 km');
    // A route without a name is named by its places.
    expect(routeDetail({ ...chosen, routeId: 'client-2' }, [otherRoute], null)).toBe('Koti → Testiasiakas · km ei tiedossa');
    expect(routeDetail(createEmptyRouteSelection(), [shopRoute], null)).toBe('');
  });

  it('offers the route chosen at planning first, then the home visit of the client', () => {
    const planned = { kind: 'client' as const, routeId: 'client-2', name: '', legs: otherRoute.legs };
    expect(automaticRoute(planned, [shopRoute, otherRoute], null)).toMatchObject({
      kind: 'client',
      routeId: 'client-2',
      origin: 'planned',
    });
    expect(automaticRoute(null, [shopRoute, otherRoute], null)).toMatchObject({ routeId: 'client-1', origin: 'auto' });
    expect(automaticRoute(null, [otherRoute], null)).toBeNull();

    // A planned route that is no longer saved is offered as an editable copy of its legs.
    const gone = { kind: 'manual' as const, routeId: '', name: 'Kertareitti', legs: [{ from: 'Koti', to: 'Apteekki', distanceKm: '3.00' }] };
    const copy = automaticRoute(gone, [shopRoute], null);
    expect(copy).toMatchObject({ kind: 'manual', name: 'Kertareitti', origin: 'planned' });
    expect(copy?.legs[0]).toMatchObject({ from: 'Koti', to: 'Apteekki', distance: '3,00' });
    expect(hasUserRoute(copy ?? createEmptyRouteSelection())).toBe(false);
  });

  it('sends copies of the legs of a saved route, so that an edit never changes the route', () => {
    const selection = { ...createEmptyRouteSelection(), kind: 'own' as const, routeId: 'own-1' };
    const legs = selectedTripLegs(selection, [shopRoute], [ownRoute]);
    expect(legs).toHaveLength(1);
    if (legs === null) {
      return;
    }
    expect(legs[0]).toMatchObject({ from: 'Koti', to: 'Toimisto', distance: '12,00' });
    legs[0].distance = '99';
    expect(ownRoute.legs[0].distanceKm).toBe('12.00');

    expect(selectedTripLegs(createEmptyRouteSelection(), [shopRoute], [ownRoute])).toBeNull();
    const manual = { ...createEmptyRouteSelection(), kind: 'manual' as const, legs: [leg('', '')] };
    expect(selectedTripLegs(manual, null, null)).toBeNull();
  });

  it('keeps a copy of the chosen route with a plan', () => {
    const chosen = { ...createEmptyRouteSelection(), routeId: 'client-1', origin: 'user' as const };
    const planned = toPlannedRoute(chosen, [shopRoute], null);
    expect(planned).toMatchObject({ kind: 'client', routeId: 'client-1', name: 'Testikauppa' });
    expect(planned?.legs).toEqual(shopRoute.legs);
    expect(planned?.legs[0]).not.toBe(shopRoute.legs[0]);

    const manual = {
      ...createEmptyRouteSelection(),
      kind: 'manual' as const,
      legs: [leg(' Koti ', 'Kauppa', '4,8'), leg('', ''), leg('Kauppa', 'Koti', 'x')],
    };
    expect(toPlannedRoute(manual, null, null)?.legs).toEqual([
      { from: 'Koti', to: 'Kauppa', distanceKm: '4.80' },
      { from: 'Kauppa', to: 'Koti', distanceKm: null },
    ]);
    expect(toPlannedRoute(createEmptyRouteSelection(), [shopRoute], null)).toBeNull();
  });

  it('builds the legs between the chosen places with the known distances, and back to the start', () => {
    const places = ['Koti', 'Testiasiakas', 'Apteekki'];
    expect(rowsOf(legsForPlaces(places, true, [], testDistance))).toEqual([
      ['Koti', 'Testiasiakas', '5,20'],
      ['Testiasiakas', 'Apteekki', '3,10'],
      ['Apteekki', 'Koti', '8,00'],
    ]);
    expect(rowsOf(legsForPlaces(places, false, [], testDistance))).toHaveLength(2);
    // An empty place is skipped, and an unknown distance is left for the user.
    expect(rowsOf(legsForPlaces(['Koti', '', 'Kauppa'], false, [], testDistance))).toEqual([['Koti', 'Kauppa', '']]);
    expect(legsForPlaces(['Koti', ''], true, [], testDistance)).toEqual([]);
  });

  it('keeps a corrected distance of a leg that stays, and counts a changed leg again', () => {
    const first = legsForPlaces(['Koti', 'Testiasiakas', 'Apteekki'], false, [], testDistance);
    const corrected = [{ ...first[0], distance: '6' }, first[1]];
    const changed = legsForPlaces(['Koti', 'Testiasiakas', 'Kauppa'], false, corrected, testDistance);
    expect(rowsOf(changed)).toEqual([
      ['Koti', 'Testiasiakas', '6'],
      ['Testiasiakas', 'Kauppa', ''],
    ]);
    // The rows keep their keys, so the fields keep their place on the screen.
    expect(changed[0].key).toBe(first[0].key);
    expect(changed[1].key).toBe(first[1].key);
  });

  it('copies a saved route as a manual route with its places and the return', () => {
    const copy = copiedRoute(shopRoute.name, shopRoute.id, shopRoute.legs);
    expect(copy).toMatchObject({
      kind: 'manual',
      routeId: 'client-1',
      name: 'Testikauppa',
      places: ['Koti', 'Testiasiakas', 'Kauppa', 'Testiasiakas'],
      includeReturn: true,
      origin: 'user',
    });
    expect(copy.legs).toHaveLength(4);
    const oneWay = copiedRoute('', '', [{ from: 'Koti', to: 'Toimisto', distanceKm: '12.00' }]);
    expect(oneWay).toMatchObject({ places: ['Koti', 'Toimisto'], includeReturn: false });
    expect(routeChoiceValue(copy)).toBe('manual');
    expect(routeChoiceValue({ ...createEmptyRouteSelection(), routeId: 'client-1' })).toBe('client:client-1');
    expect(routeChoiceValue(createEmptyRouteSelection())).toBe('');
  });

  it('asks for every place of a manual route once any place besides the start is chosen', () => {
    const manual = { ...createEmptyRouteSelection(), kind: 'manual' as const };
    expect(placeErrors(manual, 'trip-leg')).toEqual({});
    expect(placeErrors({ ...manual, places: ['Koti', '', 'Kauppa'] }, 'trip-leg')).toEqual({
      'trip-leg-place-1': 'Valitse välikohde.',
    });
    expect(placeErrors({ ...manual, places: ['Koti', 'Kauppa', ''] }, 'stop')).toEqual({
      'stop-place-2': 'Valitse määränpää.',
    });
    // A saved route has no place fields.
    expect(placeErrors({ ...createEmptyRouteSelection(), places: ['Koti', '', 'Kauppa'] }, 'trip-leg')).toEqual({});
  });

  it('offers home, the clients, the named places and the places of the route once each', () => {
    const clients = [
      { id: 1, name: 'Testiasiakas' },
      { id: 2, name: 'Koti' },
    ];
    const selection = { ...createEmptyRouteSelection(), places: ['Koti', 'Vanha kohde'] };
    expect(placeNamesFor(clients, ['Hilman lähikauppa', 'Testiasiakas'], selection)).toEqual([
      'Koti',
      'Testiasiakas',
      'Hilman lähikauppa',
      'Vanha kohde',
    ]);
  });
});

describe('manual completion rules', () => {
  const services: ServiceOption[] = [
    { id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00', defaultDurationMinutes: 45 },
    { id: 2, name: 'Toinen palvelu', defaultHourlyRate: null },
  ];

  function manual(changes: Partial<ManualCompletionDraft>): ManualCompletionDraft {
    return { ...createEmptyManualDraft(now), ...changes };
  }

  it('starts from today and fills the default service and its price of the client', () => {
    const draft = createEmptyManualDraft(now);
    expect(draft.date).toBe('2026-12-08');
    const client = { id: 5, name: 'Testiasiakas', defaultServiceId: 1 };
    expect(clientDefaults(client, draft, services)).toEqual({ serviceId: '1', price: '32,00' });
    // A service the user already chose is kept.
    expect(clientDefaults(client, { ...draft, serviceId: '2' }, services)).toEqual({});
    expect(clientDefaults({ id: 6, name: 'Toinen' }, draft, services)).toEqual({});
  });

  it('ends at the start plus the usual length of the service, else now, else nothing', () => {
    expect(manualDefaultEnd(manual({ serviceId: '1', startTime: '10:00' }), services, now)).toEqual({
      endTime: '10:45',
      endInstant: '2026-12-08T08:45:00.000Z',
    });
    // 12:15 + 45 min is still to come at 12:30, so the visit ends now.
    expect(manualDefaultEnd(manual({ serviceId: '1', startTime: '12:15' }), services, now).endTime).toBe('12:30');
    // An earlier day without a usual length leaves the end to the user.
    expect(manualDefaultEnd(manual({ serviceId: '2', date: '2026-12-07', startTime: '10:00' }), services, now).endTime).toBe('');
    // The end never moves to the next day.
    expect(manualDefaultEnd(manual({ serviceId: '1', date: '2026-12-07', startTime: '23:30' }), services, now).endTime).toBe('');
    expect(calculateManualMinutes(manual({ startTime: '10:00', endTime: '10:45' }))).toBe(45);
    expect(calculateManualMinutes(manual({ startTime: '10:00', endTime: '09:00' }))).toBeNull();
  });

  it('finds a planned visit of the same client and day', () => {
    const visits: PlannedVisitSummary[] = [
      { id: 1, clientId: 5, serviceId: 1, plannedWeek: null, plannedDate: '2026-12-07', plannedAt: '2026-12-07T22:30:00.000Z', plannedDurationMinutes: null, price: null },
      { id: 2, clientId: 6, serviceId: 1, plannedWeek: null, plannedDate: '2026-12-06', plannedAt: null, plannedDurationMinutes: null, price: null },
    ];
    // 22:30 UTC is already 00:30 of the next day in Helsinki.
    expect(findSamePlannedVisit(visits, '5', '2026-12-08')?.id).toBe(1);
    expect(findSamePlannedVisit(visits, '5', '2026-12-07')).toBeNull();
    expect(findSamePlannedVisit(visits, '6', '2026-12-06')?.id).toBe(2);
    expect(findSamePlannedVisit(visits, '', '2026-12-06')).toBeNull();
  });

  it('sends only the accepted fields and never a distance', () => {
    const draft = manual({ clientId: '5', serviceId: '1', price: '32,00', date: '2026-12-07', startTime: '10:00', endTime: '11:00' });
    const result = buildManualCompletion(draft, 'Muistiinpano', services, now, [leg('Koti', 'Kauppa', '4,8')]);
    expect(result.errors).toEqual({});
    expect(result.request).toEqual({
      client_id: 5,
      service_id: 1,
      started_at: '2026-12-07T08:00:00.000Z',
      ended_at: '2026-12-07T09:00:00.000Z',
      price: '32.00',
      note: 'Muistiinpano',
    });
    expect(result.trip).toEqual({ legs: [{ start_location: 'Koti', destination: 'Kauppa', distance_km: '4.80' }] });
    expect(buildManualCompletion(draft, '', services, now, null).trip).toBeNull();
  });

  it('refuses a missing client or service, a future day and an end before the start', () => {
    const empty = buildManualCompletion(manual({ startTime: '10:00', endTime: '11:00' }), '', services, now, null);
    expect(empty.request).toBeNull();
    expect(empty.errors['manual-client']).toBe('Valitse asiakas.');
    expect(empty.errors['manual-service']).toBe('Valitse palvelu.');

    const base = { clientId: '5', serviceId: '1', price: '32,00', startTime: '10:00', endTime: '11:00' };
    const future = buildManualCompletion(manual({ ...base, date: '2026-12-09' }), '', services, now, null);
    expect(future.errors['manual-date']).toBe('Päivä ei voi olla tulevaisuudessa.');

    const later = buildManualCompletion(manual({ ...base, startTime: '12:00', endTime: '12:45' }), '', services, now, null);
    expect(later.errors['manual-end']).toBe('Päättymisaika ei voi olla tulevaisuudessa.');

    const backwards = buildManualCompletion(manual({ ...base, endTime: '09:00' }), '', services, now, null);
    expect(backwards.errors['manual-end']).toBe('Päättymisajan on oltava alkamisajan jälkeen.');

    const noPrice = buildManualCompletion(manual({ ...base, price: '' }), '', services, now, null);
    expect(noPrice.errors['visit-price']).toBe('Anna hinta euroina, esimerkiksi 32,50.');

    const halfLeg = buildManualCompletion(manual(base), '', services, now, [leg('Koti', '')]);
    expect(halfLeg.request).toBeNull();
    expect(Object.values(halfLeg.errors)).toContain('Anna määränpää.');
  });
});
