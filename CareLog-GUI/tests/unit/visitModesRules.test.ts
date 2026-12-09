import { describe, expect, it } from 'vitest';
import {
  buildCompletion,
  buildTrip,
  calculateActualMinutes,
  checkReceiptFile,
  createEmptyCompletionDraft,
  defaultEnd,
  describePlannedVisit,
  plannedMinutesOf,
  prefillFromVisit,
  serviceMinutesOf,
  withoutRemovedLegErrors,
} from '../../src/features/visits/completionRules';
import {
  buildDetailedVisit,
  buildPlannedVisit,
  calculatePlannedMinutes,
  createEmptyDraft,
  createEmptyPlanExtras,
  createRouteLeg,
  formatDuration,
  hasDetailedExtras,
} from '../../src/features/visits/visitRules';
import type { CompletionDraft, PlannedVisitSummary, RouteLegDraft, ServiceOption } from '../../src/types/visit';

// 12:30 on Tuesday 8 December 2026 in Helsinki.
const now = new Date('2026-12-08T10:30:00Z');

// The first service has a usual length; the second has none, as every service from the backend.
const services: ServiceOption[] = [
  { id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00', defaultDurationMinutes: 90 },
  { id: 2, name: 'Toinen palvelu', defaultHourlyRate: null },
];
const options = { clients: [{ id: 5, name: 'Testiasiakas' }], services };

const timedVisit: PlannedVisitSummary = {
  id: 101,
  clientId: 5,
  serviceId: 1,
  plannedWeek: null,
  plannedDate: '2026-12-07',
  plannedAt: '2026-12-07T12:00:00.000Z',
  plannedDurationMinutes: 60,
  price: '32.00',
};
const dateOnlyVisit: PlannedVisitSummary = {
  ...timedVisit,
  id: 102,
  plannedAt: null,
  plannedDate: '2026-12-06',
  plannedDurationMinutes: null,
  price: '32.00',
};
const weekOnlyVisit: PlannedVisitSummary = {
  ...dateOnlyVisit,
  id: 103,
  plannedDate: null,
  plannedWeek: '2026-12-07',
};

function leg(from: string, to: string, distance = ''): RouteLegDraft {
  return { ...createRouteLeg(from), to, distance };
}

function completion(changes: Partial<CompletionDraft>): CompletionDraft {
  return {
    ...createEmptyCompletionDraft(now),
    visitId: '101',
    startDate: '2026-12-07',
    startTime: '14:00',
    endDate: '2026-12-07',
    endTime: '15:30',
    ...changes,
  };
}

function plan() {
  return { ...createEmptyDraft(), clientId: '5', serviceId: '1', price: '32,00' };
}

describe('detailed visit rules', () => {
  it('sends the same request as quick entry while the extra options keep their defaults', () => {
    const result = buildDetailedVisit(plan(), createEmptyPlanExtras(), services, now);
    expect(result.request).toEqual({
      client_id: 5,
      service_id: 1,
      planned_date: '2026-12-08',
      planned_at: '2026-12-08T07:00:00.000Z',
      price: '32.00',
    });
  });

  it('adds the priority only when it is not the normal one', () => {
    for (const [priority, expected] of [
      [1, 1],
      [3, 3],
    ]) {
      const extras = { ...createEmptyPlanExtras(), priority };
      expect(buildDetailedVisit(plan(), extras, services, now).request?.priority).toBe(expected);
    }
    for (const priority of [2, 7, 0]) {
      const extras = { ...createEmptyPlanExtras(), priority };
      expect(buildDetailedVisit(plan(), extras, services, now).request).not.toHaveProperty('priority');
    }
  });

  it('adds a written work description and rejects one that is too long', () => {
    const blank = { ...createEmptyPlanExtras(), description: '   ' };
    expect(buildDetailedVisit(plan(), blank, services, now).request).not.toHaveProperty('description');

    const written = { ...createEmptyPlanExtras(), description: 'Synteettinen kuvaus' };
    expect(buildDetailedVisit(plan(), written, services, now).request?.description).toBe('Synteettinen kuvaus');

    // 21846 three-byte characters are 65538 bytes, over the backend limit of 65535.
    const tooLong = { ...createEmptyPlanExtras(), description: '€'.repeat(21846) };
    const result = buildDetailedVisit(plan(), tooLong, services, now);
    expect(result.request).toBeNull();
    expect(result.errors.description).toBe('Työn kuvaus on liian pitkä.');
  });

  it('rejects a null character in the note and in the work description, as the backend does', () => {
    const quick = buildPlannedVisit({ ...plan(), note: 'Avain\u0000' }, services, now);
    expect(quick.request).toBeNull();
    expect(quick.errors.note).toBe('Muistiinpanossa on merkki, jota ei voi tallentaa.');

    const extras = { ...createEmptyPlanExtras(), description: 'Kuvaus\u0000' };
    const detailed = buildDetailedVisit(plan(), extras, services, now);
    expect(detailed.request).toBeNull();
    expect(detailed.errors.description).toBe('Työn kuvauksessa on merkki, jota ei voi tallentaa.');

    // Other unusual characters are allowed.
    const emoji = buildDetailedVisit({ ...plan(), note: 'Kahvi ☕ 😀' }, { ...createEmptyPlanExtras(), description: 'Ok ✓' }, services, now);
    expect(emoji.errors).toEqual({});
  });

  it('knows when details that only the detailed view sends or shows were given', () => {
    expect(hasDetailedExtras(createEmptyPlanExtras())).toBe(false);
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), description: '   ' })).toBe(false);
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), priority: 1 })).toBe(true);
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), description: 'Kuvaus' })).toBe(true);
    const typed = { ...createEmptyPlanExtras().route, kind: 'manual' as const, legs: [leg('Koti', '')], origin: 'user' as const };
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), route: typed })).toBe(true);
    // A route the view offered is not the user's own detail.
    const offered = { ...createEmptyPlanExtras().route, routeId: 'client-1', origin: 'auto' as const };
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), route: offered })).toBe(false);
    expect(hasDetailedExtras({ ...createEmptyPlanExtras(), route: { ...offered, origin: 'user' } })).toBe(true);
  });

  it('never sends a planned route, which has no backend storage', () => {
    const route = { ...createEmptyPlanExtras().route, kind: 'manual' as const, legs: [leg('Koti', 'Kauppa')], origin: 'user' as const };
    const extras = { ...createEmptyPlanExtras(), route };
    const request = buildDetailedVisit(plan(), extras, services, now).request;
    expect(JSON.stringify(request)).not.toContain('Kauppa');
    expect(request).toEqual({
      client_id: 5,
      service_id: 1,
      planned_date: '2026-12-08',
      planned_at: '2026-12-08T07:00:00.000Z',
      price: '32.00',
    });
  });

  it('keeps the quick entry errors', () => {
    const result = buildDetailedVisit(createEmptyDraft(), createEmptyPlanExtras(), services, now);
    expect(result.request).toBeNull();
    expect(result.errors.clientId).toBe('Valitse asiakas.');
    expect(result.errors.serviceId).toBe('Valitse palvelu.');
  });

  it('shows durations the Finnish way', () => {
    expect(formatDuration(150)).toBe('2 h 30 min');
    expect(formatDuration(60)).toBe('1 h');
    expect(formatDuration(45)).toBe('45 min');
  });

  it('calculates the planned duration only for a valid period, also over a clock change', () => {
    expect(calculatePlannedMinutes('2026-12-08', '09:00', '11:30')).toBe(150);
    expect(calculatePlannedMinutes('2026-12-08', '11:30', '09:00')).toBeNull();
    expect(calculatePlannedMinutes('2026-12-08', '09:00', '')).toBeNull();
    expect(calculatePlannedMinutes('', '09:00', '10:00')).toBeNull();
    // The clocks jump from 03:00 to 04:00 on 28 March 2027.
    expect(calculatePlannedMinutes('2027-03-28', '02:00', '05:00')).toBe(120);
    expect(calculatePlannedMinutes('2027-03-28', '03:30', '05:00')).toBeNull();
  });
});

describe('planned visit labels and prefill', () => {
  it('describes a visit by its service, client and planned time', () => {
    expect(describePlannedVisit(timedVisit, options)).toEqual({
      title: 'Testipalvelu',
      client: 'Testiasiakas',
      when: 'Ma 7.12. klo 14:00–15:00',
    });
    expect(describePlannedVisit(dateOnlyVisit, options).when).toBe('Su 6.12.');
    expect(describePlannedVisit(weekOnlyVisit, options).when).toBe('Viikko 50');
    expect(describePlannedVisit({ ...weekOnlyVisit, plannedWeek: '2026-12-28' }, options).when).toBe('Viikko 53');
    expect(describePlannedVisit({ ...weekOnlyVisit, plannedWeek: '2027-01-04' }, options).when).toBe('Viikko 1');
  });

  it('does not show unknown names as anything else', () => {
    const label = describePlannedVisit({ ...timedVisit, clientId: 99, serviceId: 99 }, options);
    expect(label.title).toBe('Tuntematon palvelu');
    expect(label.client).toBe('Tuntematon asiakas');
  });

  it('copies the planned start and ends a visit of an earlier day as planned', () => {
    expect(prefillFromVisit(timedVisit, services, now)).toEqual({
      visitId: '101',
      chosenVisit: timedVisit,
      startDate: '2026-12-07',
      startTime: '14:00',
      startInstant: '2026-12-07T12:00:00.000Z',
      endDate: '2026-12-07',
      endTime: '15:00',
      endInstant: '2026-12-07T13:00:00.000Z',
      endEdited: false,
    });
  });

  it('ends a visit an hour later across the autumn clock change, not two', () => {
    // 25.10.2026 02:30 summer time plus 60 minutes is 03:30 summer time. The clocks go back at
    // 04:00, so 03:30 is shown twice that night; the remembered moment tells which one is meant.
    const autumn: PlannedVisitSummary = {
      ...timedVisit,
      plannedDate: '2026-10-25',
      plannedAt: '2026-10-24T23:30:00.000Z',
      plannedDurationMinutes: 60,
      price: '32.00',
    };
    const later = new Date('2026-10-26T10:00:00Z');
    const prefill = prefillFromVisit(autumn, services, later);
    expect(prefill).toMatchObject({
      startDate: '2026-10-25',
      startTime: '02:30',
      endDate: '2026-10-25',
      endTime: '03:30',
      endInstant: '2026-10-25T00:30:00.000Z',
    });

    const draft = { ...createEmptyCompletionDraft(later), ...prefill };
    expect(calculateActualMinutes(draft)).toBe(60);
    const result = buildCompletion(draft, [autumn], later);
    expect(result.errors).toEqual({});
    expect(result.request).toEqual({
      started_at: '2026-10-24T23:30:00.000Z',
      ended_at: '2026-10-25T00:30:00.000Z',
    });

    // Once the user types another end, the remembered moment is no longer used.
    const edited = { ...draft, endTime: '03:45', endInstant: '', endEdited: true };
    expect(buildCompletion(edited, [autumn], later).request).not.toBeNull();
  });

  it('ends a visit of today as planned once the planned end has passed', () => {
    const today = { ...timedVisit, plannedDate: '2026-12-08', plannedAt: '2026-12-08T07:00:00.000Z' };
    expect(prefillFromVisit(today, services, now)).toMatchObject({
      startDate: '2026-12-08',
      startTime: '09:00',
      endDate: '2026-12-08',
      endTime: '10:00',
    });
  });

  it('invents no time for a visit planned without one', () => {
    // The day is known but not the time, so no end can be counted yet; "now" is not used.
    expect(prefillFromVisit(dateOnlyVisit, services, now)).toMatchObject({
      startDate: '2026-12-06',
      startTime: '',
      endDate: '',
      endTime: '',
    });
    // Without a day the end waits for the start as well.
    expect(prefillFromVisit(weekOnlyVisit, services, now)).toMatchObject({
      startDate: '',
      startTime: '',
      endDate: '',
      endTime: '',
    });
  });
});

describe('default end of a completed visit', () => {
  const longServices: ServiceOption[] = [{ ...services[0], defaultDurationMinutes: 14 * 60 }];

  it('1. uses the planned end when it has passed, on any day', () => {
    expect(defaultEnd(timedVisit, '2026-12-07', '14:00', services, now)).toEqual({
      endDate: '2026-12-07',
      endTime: '15:00',
      source: 'planned',
    });
    // Today, and exactly at the current moment.
    expect(defaultEnd(timedVisit, '2026-12-08', '11:30', services, now)).toEqual({
      endDate: '2026-12-08',
      endTime: '12:30',
      source: 'planned',
    });
    // The plan wins over the usual length of the service.
    expect(defaultEnd(timedVisit, '2026-12-06', '10:00', services, now).endTime).toBe('11:00');
  });

  it('2. uses the current moment today without a plan or before the planned end', () => {
    const now1230 = { endDate: '2026-12-08', endTime: '12:30', source: 'now' };
    expect(defaultEnd(timedVisit, '2026-12-08', '12:00', services, now)).toEqual(now1230);
    expect(defaultEnd(dateOnlyVisit, '2026-12-08', '09:00', services, now)).toEqual(now1230);
    expect(defaultEnd(timedVisit, '2026-12-08', '', services, now)).toEqual(now1230);
    expect(defaultEnd(null, '2026-12-08', '09:00', services, now)).toEqual(now1230);
  });

  it('3. uses the usual length of the service on an earlier day without a plan', () => {
    expect(defaultEnd(dateOnlyVisit, '2026-12-06', '10:00', services, now)).toEqual({
      endDate: '2026-12-06',
      endTime: '11:30',
      source: 'service',
    });
    expect(plannedMinutesOf({ ...timedVisit, plannedDurationMinutes: 0 })).toBeNull();
    expect(serviceMinutesOf(timedVisit, services)).toBe(90);
    expect(serviceMinutesOf({ ...timedVisit, serviceId: 2 }, services)).toBeNull();
  });

  it('4. leaves the end empty otherwise, and never uses the current moment for an earlier day', () => {
    const unknownLength = { ...dateOnlyVisit, serviceId: 2 };
    expect(defaultEnd(unknownLength, '2026-12-06', '10:00', services, now)).toEqual({
      endDate: '',
      endTime: '',
      source: 'no-duration',
    });
    expect(defaultEnd(null, '2026-12-06', '10:00', services, now).source).toBe('no-duration');
    // A planned end that has not passed yet.
    const longVisit = { ...timedVisit, plannedDurationMinutes: 14 * 60 };
    expect(defaultEnd(longVisit, '2026-12-07', '23:30', services, now)).toEqual({
      endDate: '',
      endTime: '',
      source: 'planned-future',
    });
    // The start is not complete: no time, a time that does not exist, no day, or a later day.
    expect(defaultEnd(timedVisit, '2026-12-07', '', services, now).source).toBe('no-start');
    expect(defaultEnd(timedVisit, '2026-03-29', '03:30', services, now).source).toBe('no-start');
    expect(defaultEnd(timedVisit, '', '09:00', services, now).source).toBe('no-start');
    expect(defaultEnd(timedVisit, '2026-12-09', '09:00', services, now).source).toBe('no-start');
  });

  it('moves the end to the next day after midnight', () => {
    expect(defaultEnd(timedVisit, '2026-12-06', '23:30', services, now)).toEqual({
      endDate: '2026-12-07',
      endTime: '00:30',
      source: 'planned',
    });
    expect(defaultEnd(dateOnlyVisit, '2026-12-06', '23:00', services, now)).toEqual({
      endDate: '2026-12-07',
      endTime: '00:30',
      source: 'service',
    });
  });

  it('adds the minutes to the moment on the days the clocks change', () => {
    // 02:30 plus one real hour is 04:30, because the hour from 03:00 to 04:00 is skipped.
    expect(defaultEnd(timedVisit, '2026-03-29', '02:30', services, now)).toMatchObject({
      endDate: '2026-03-29',
      endTime: '04:30',
    });
    // On the day the clocks turn back, 02:30 plus 90 real minutes is 03:00.
    expect(defaultEnd(dateOnlyVisit, '2026-10-25', '02:30', services, now)).toMatchObject({
      endDate: '2026-10-25',
      endTime: '03:00',
    });
  });

  it('does not move a service end that is in the future; the check at saving blocks it', () => {
    const end = defaultEnd(dateOnlyVisit, '2026-12-07', '23:30', longServices, now);
    expect(end).toEqual({ endDate: '2026-12-08', endTime: '13:30', source: 'service' });
    const draft = completion({
      visitId: '102',
      startDate: '2026-12-07',
      startTime: '23:30',
      endDate: end.endDate,
      endTime: end.endTime,
    });
    expect(buildCompletion(draft, [dateOnlyVisit], now).errors).toEqual({
      'complete-end': 'Päättymisaika ei voi olla tulevaisuudessa.',
    });
  });
});

describe('completion rules', () => {
  const visits = [timedVisit, dateOnlyVisit];

  it('builds the completion request with UTC times and the note', () => {
    const result = buildCompletion(completion({ note: 'Testimuistiinpano' }), visits, now);
    expect(result.errors).toEqual({});
    expect(result.visitId).toBe(101);
    expect(result.request).toEqual({
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:30:00.000Z',
      note: 'Testimuistiinpano',
    });
    expect(result.trip).toBeNull();
  });

  it('leaves out an empty note', () => {
    expect(buildCompletion(completion({ note: '  ' }), visits, now).request).not.toHaveProperty('note');
  });

  it('requires a visit from the list before the times are checked', () => {
    const result = buildCompletion(
      completion({ visitId: '999', startDate: '', startTime: '', endDate: '', endTime: '' }),
      visits,
      now,
    );
    expect(result.request).toBeNull();
    expect(result.errors).toEqual({ 'complete-visit': 'Valitse käynti.' });
  });

  it('requires every time value', () => {
    const result = buildCompletion(
      completion({ startDate: '', startTime: '', endDate: '', endTime: '' }),
      visits,
      now,
    );
    expect(result.request).toBeNull();
    expect(result.errors).toEqual({
      'complete-start-date': 'Valitse alkamispäivä.',
      'complete-start': 'Anna alkamisaika, esimerkiksi 09:00.',
      'complete-end-date': 'Valitse päättymispäivä.',
      'complete-end': 'Anna päättymisaika, esimerkiksi 15:00.',
    });
  });

  it('blocks a start or an end in the future, compared with the given moment', () => {
    const laterToday = buildCompletion(completion({ startDate: '2026-12-08', startTime: '12:45' }), visits, now);
    expect(laterToday.errors['complete-start']).toBe('Alkamisaika ei voi olla tulevaisuudessa.');

    const tomorrow = buildCompletion(completion({ endDate: '2026-12-09', endTime: '08:00' }), visits, now);
    expect(tomorrow.errors['complete-end-date']).toBe('Päättymisaika ei voi olla tulevaisuudessa.');

    // The same values are valid once the moment has passed.
    const later = new Date('2026-12-08T11:00:00Z');
    expect(buildCompletion(completion({ endDate: '2026-12-08', endTime: '12:45' }), visits, later).errors).toEqual({});
    expect(buildCompletion(completion({ endDate: '2026-12-08', endTime: '12:45' }), visits, now).errors).toEqual({
      'complete-end': 'Päättymisaika ei voi olla tulevaisuudessa.',
    });
  });

  it('requires the end to be after the start', () => {
    for (const endTime of ['14:00', '13:59']) {
      const result = buildCompletion(completion({ endTime }), visits, now);
      expect(result.errors['complete-end']).toBe('Päättymisajan on oltava alkamisajan jälkeen.');
    }
  });

  it('rejects a time that does not exist because of the clock change', () => {
    const result = buildCompletion(completion({ startDate: '2026-03-29', startTime: '03:30' }), visits, now);
    expect(result.errors['complete-start']).toBe('Tätä kellonaikaa ei ole valittuna päivänä (kesäaika alkaa).');
  });

  it('measures the actual duration in real time over the autumn clock change', () => {
    // The hour from 03:00 to 04:00 occurs twice on 25 October 2026.
    const draft = completion({ startDate: '2026-10-25', startTime: '02:00', endDate: '2026-10-25', endTime: '05:00' });
    expect(calculateActualMinutes(draft)).toBe(240);
    expect(calculateActualMinutes(completion({ endTime: '13:00' }))).toBeNull();
  });

  it('rejects a note that is too long', () => {
    const result = buildCompletion(completion({ note: '€'.repeat(21846) }), visits, now);
    expect(result.errors['visit-note']).toBe('Muistiinpano on liian pitkä.');
  });

  it('rejects a null character in the note, as the backend does', () => {
    const result = buildCompletion(completion({ note: 'Muistiinpano\u0000' }), visits, now);
    expect(result.request).toBeNull();
    expect(result.errors).toEqual({ 'visit-note': 'Muistiinpanossa on merkki, jota ei voi tallentaa.' });
  });

  it('adds the trip only when a leg was entered and blocks everything on an invalid leg', () => {
    const withTrip = buildCompletion(completion({}), visits, now, [leg(' Koti ', 'Kauppa', '4,8'), leg('', '', '')]);
    expect(withTrip.trip).toEqual({
      legs: [{ start_location: 'Koti', destination: 'Kauppa', distance_km: '4.80' }],
    });
    expect(buildCompletion(completion({}), visits, now, null).trip).toBeNull();

    const result = buildCompletion(completion({}), visits, now, [leg('Koti', '')]);
    expect(result.request).toBeNull();
    expect(Object.values(result.errors)).toEqual(['Anna määränpää.']);
  });
});

describe('driven trip rules', () => {
  it('ignores completely empty rows', () => {
    expect(buildTrip([leg('', ''), leg(' ', ' ', ' ')], 'trip-leg')).toEqual({ errors: {}, request: null });
  });

  it('accepts a Finnish comma and leaves an empty distance unknown', () => {
    const result = buildTrip([leg('Koti', 'Kauppa', '12,5'), leg('Kauppa', 'Koti', ''), leg('A', 'B', '0')], 'trip-leg');
    expect(result.request?.legs).toEqual([
      { start_location: 'Koti', destination: 'Kauppa', distance_km: '12.50' },
      { start_location: 'Kauppa', destination: 'Koti', distance_km: null },
      { start_location: 'A', destination: 'B', distance_km: '0.00' },
    ]);
    expect(buildTrip([leg('A', 'B', '99999999,99')], 'trip-leg').request?.legs[0].distance_km).toBe('99999999.99');
  });

  it('reports a half-filled row by its fields', () => {
    const row = leg('', '', '3');
    const result = buildTrip([row], 'trip-leg');
    expect(result.request).toBeNull();
    expect(result.errors).toEqual({
      [`trip-leg-${row.key}-from`]: 'Anna lähtöpaikka.',
      [`trip-leg-${row.key}-to`]: 'Anna määränpää.',
    });
  });

  it('rejects invalid kilometres', () => {
    for (const distance of ['-1', '4,567', '1e3', 'abc', '100000000', ',5', '4.']) {
      const row = leg('A', 'B', distance);
      expect(buildTrip([row], 'trip-leg').errors[`trip-leg-${row.key}-distance`], distance).toBe(
        'Anna kilometrit numerona, esimerkiksi 4,8.',
      );
    }
  });

  it('rejects a total that does not fit the backend column', () => {
    const first = leg('A', 'B', '99999999,99');
    const second = leg('B', 'C', '0,01');
    const result = buildTrip([first, second], 'trip-leg');
    expect(result.request).toBeNull();
    expect(result.errors).toEqual({ [`trip-leg-${second.key}-distance`]: 'Kilometrien yhteismäärä on liian suuri.' });
  });

  it('rejects place names the backend cannot store', () => {
    for (const name of ['Koti\u0000', 'Koti\ud800']) {
      const row = leg('Kauppa', name);
      expect(buildTrip([row], 'trip-leg').errors[`trip-leg-${row.key}-to`]).toBe(
        'Paikan nimessä on merkki, jota ei voi tallentaa.',
      );
    }
    expect(buildTrip([leg('Kahvila ☕', 'Määränpää 😀')], 'trip-leg').errors).toEqual({});
  });

  it('forgets the errors of a removed row and keeps the others', () => {
    const first = leg('', '', '3');
    const second = leg('Koti', '');
    const errors = buildTrip([first, second], 'trip-leg').errors;
    expect(Object.keys(errors)).toHaveLength(3);
    expect(withoutRemovedLegErrors(errors, [first, second], [second], 'trip-leg')).toEqual({
      [`trip-leg-${second.key}-to`]: 'Anna määränpää.',
    });
  });

  it('limits a place to 255 characters', () => {
    const row = leg('a'.repeat(256), 'b'.repeat(255));
    const result = buildTrip([row], 'trip-leg');
    expect(result.errors).toEqual({ [`trip-leg-${row.key}-from`]: 'Paikan nimi voi olla enintään 255 merkkiä.' });
  });
});

describe('receipt check', () => {
  const tenMegabytes = 10 * 1024 * 1024;

  it('accepts images, and PDF files only from the file picker', () => {
    expect(checkReceiptFile({ type: 'image/jpeg', size: 1000 }, false)).toBe('');
    expect(checkReceiptFile({ type: 'application/pdf', size: 1000 }, true)).toBe('');
    expect(checkReceiptFile({ type: 'application/pdf', size: 1000 }, false)).toBe('Valitse kuva.');
    expect(checkReceiptFile({ type: 'text/plain', size: 10 }, true)).toBe('Valitse kuva tai PDF-tiedosto.');
  });

  it('limits the size to 10 MB', () => {
    expect(checkReceiptFile({ type: 'image/png', size: tenMegabytes }, true)).toBe('');
    expect(checkReceiptFile({ type: 'image/png', size: tenMegabytes + 1 }, true)).toBe(
      'Tiedosto on liian suuri. Enimmäiskoko on 10 Mt.',
    );
  });
});
