import { describe, expect, it } from 'vitest';
import {
  buildPlannedVisit,
  calculateResultCents,
  createEmptyDraft,
  formatEuros,
} from '../../src/features/visits/visitRules';
import { dateInVisitZone, isCalendarDate, parseTime, toInstant } from '../../src/features/visits/visitTime';
import type { VisitDraft } from '../../src/types/visit';

const services = [
  { id: 1, name: 'Asiakaskäynti', defaultHourlyRate: '32.00' },
  { id: 2, name: 'Konsultointi', defaultHourlyRate: null },
];
// 10:00 on 8 December 2026 in Helsinki.
const now = new Date('2026-12-08T08:00:00Z');

function build(changes: Partial<VisitDraft>) {
  const draft = { ...createEmptyDraft(), clientId: '5', serviceId: '1', price: '32,00', ...changes };
  return buildPlannedVisit(draft, services, now);
}

describe('visit time handling', () => {
  it('accepts typed times, also outside the quick hour choices', () => {
    expect(parseTime('9')).toBe(540);
    expect(parseTime('930')).toBe(570);
    expect(parseTime('9.30')).toBe(570);
    expect(parseTime('00:00')).toBe(0);
    expect(parseTime('06:15')).toBe(375);
    expect(parseTime('23:59')).toBe(1439);
  });

  it('rejects impossible times', () => {
    for (const value of ['', '24:00', '12:60', '9:5', 'abc', '12345', '-1:00', '1:2:3', '1 0:00']) {
      expect(parseTime(value)).toBeNull();
    }
  });

  it('uses the Helsinki calendar day and offset in winter and summer', () => {
    expect(dateInVisitZone(new Date('2026-12-08T22:30:00Z'))).toBe('2026-12-09');
    expect(toInstant('2026-12-08', 540)?.toISOString()).toBe('2026-12-08T07:00:00.000Z');
    expect(toInstant('2027-07-01', 540)?.toISOString()).toBe('2027-07-01T06:00:00.000Z');
    // The clocks jump from 03:00 to 04:00 on 28 March 2027.
    expect(toInstant('2027-03-28', 210)).toBeNull();
  });

  it('accepts only real calendar days', () => {
    expect(isCalendarDate('2028-02-29')).toBe(true);
    for (const value of ['', '2027-02-29', '2026-13-01', '26-01-01', '0001-01-01', '2026-1-1']) {
      expect(isCalendarDate(value)).toBe(false);
    }
  });
});

describe('planned visit rules', () => {
  it('builds a request that holds only backend fields', () => {
    expect(build({}).request).toEqual({
      client_id: 5,
      service_id: 1,
      planned_date: '2026-12-08',
      planned_at: '2026-12-08T07:00:00.000Z',
      price: '32.00',
    });
  });

  it('does not let an emptied price silently become the default rate', () => {
    expect(build({ price: '' }).errors.price).toBeDefined();
  });

  it('sends tomorrow, duration, edited price and note', () => {
    const result = build({ dateChoice: 'tomorrow', endTime: '11:30', price: '40,5', note: 'Avain naapurilla' });

    expect(result.request).toMatchObject({
      planned_date: '2026-12-09',
      planned_duration_minutes: 150,
      price: '40.50',
      note: 'Avain naapurilla',
    });
  });

  it('measures the real duration over a clock change', () => {
    const result = build({ dateChoice: 'other', otherDate: '2027-10-31', startTime: '02:00', endTime: '05:00' });

    expect(result.request?.planned_duration_minutes).toBe(240);
  });

  it('requires customer, service, date and start time', () => {
    const result = build({ clientId: '', serviceId: '', dateChoice: 'other', startTime: '' });

    expect(result.request).toBeNull();
    expect(Object.keys(result.errors).sort()).toEqual(['clientId', 'otherDate', 'serviceId', 'startTime']);
  });

  it('rejects an end time that is not after the start time', () => {
    for (const endTime of ['09:00', '08:00', '25:00']) {
      expect(build({ endTime }).errors.endTime).toBeDefined();
    }
  });

  it('rejects invalid prices and keeps the backend limits', () => {
    for (const price of ['-1', 'abc', '1,234', '100000000', '1.2.3', ',5', '1e3']) {
      expect(build({ price }).errors.price).toBeDefined();
    }
    expect(build({ price: '99999999,99' }).request?.price).toBe('99999999.99');
    expect(build({ price: '0' }).request?.price).toBe('0.00');
  });

  it('leaves an empty price to the backend', () => {
    expect(build({ serviceId: '2', price: '' }).request).not.toHaveProperty('price');
  });

  it('rejects a note over the backend byte limit', () => {
    expect(build({ note: 'ä'.repeat(32768) }).errors.note).toBeDefined();
  });
});

describe('result of a visit (Tulos)', () => {
  it('multiplies the hourly price by the hours, with a typed comma or a backend point', () => {
    expect(calculateResultCents('32,00', 150)).toBe(8000);
    expect(calculateResultCents('32.00', 60)).toBe(3200);
    expect(calculateResultCents('40,5', 90)).toBe(6075);
    expect(calculateResultCents('0', 60)).toBe(0);
  });

  it('rounds to whole cents half up, as ROUND(price * minutes / 60.0, 2) of the backend report', () => {
    // 32,50 €/h for 7 min is 3,7916… €.
    expect(calculateResultCents('32,50', 7)).toBe(379);
    // 45,50 €/h for 45 min is exactly 34,125 €.
    expect(calculateResultCents('45.50', 45)).toBe(3413);
    // Half a cent rounds up; just under half a cent rounds down.
    expect(calculateResultCents('0,01', 30)).toBe(1);
    expect(calculateResultCents('0,01', 29)).toBe(0);
    expect(calculateResultCents('0,30', 1)).toBe(1);
    // The largest backend price for a whole day stays exact.
    expect(calculateResultCents('99999999,99', 1440)).toBe(239999999976);
  });

  it('counts nothing while the price or the duration is missing or not valid', () => {
    for (const price of [null, '', ' ', 'abc', '-1', '1,234', ',5', '1e3', '100000000']) {
      expect(calculateResultCents(price, 60)).toBeNull();
    }
    for (const minutes of [null, 0, -30, 1.5, Number.NaN]) {
      expect(calculateResultCents('32,00', minutes)).toBeNull();
    }
  });

  it('shows euros the Finnish way', () => {
    expect(formatEuros(8000)).toBe('80,00 €');
    expect(formatEuros(3413)).toBe('34,13 €');
    expect(formatEuros(123450)).toBe('1 234,50 €');
    expect(formatEuros(0)).toBe('0,00 €');
  });
});
