import { describe, expect, it } from 'vitest';
import {
  containsToday,
  daysInPeriod,
  isReportDate,
  monthsOfYear,
  moveAnchor,
  periodOf,
  periodTitle,
  previousPeriod,
  rangeError,
  readReportState,
  shortPeriodTitle,
  writeReportState,
} from '../../src/features/reports/reportPeriods';
import type { ReportState } from '../../src/features/reports/reportPeriods';

const TODAY = '2026-12-08';

function state(changes: Partial<ReportState>): ReportState {
  return { kind: 'month', anchor: TODAY, rangeFrom: '', rangeTo: '', clientId: null, serviceId: null, ...changes };
}

describe('report state in the address', () => {
  it('falls back to the current month and drops broken values', () => {
    const read = readReportState(
      new URLSearchParams('jakso=kvartaali&pvm=2026-02-30&alku=eilen&loppu=2026-13-01&asiakas=0&palvelu=1e3'),
      TODAY,
    );
    expect(read).toEqual(state({}));
    for (const broken of ['-4', 'abc', '3.5', '', '99999999999999999999']) {
      expect(readReportState(new URLSearchParams(`asiakas=${broken}`), TODAY).clientId).toBeNull();
    }
  });

  it('falls back to the current period for a year that a report cannot show', () => {
    for (const address of ['pvm=9999-12-15', 'jakso=vuosi&pvm=9999-06-01', 'jakso=viikko&pvm=1999-12-31', 'pvm=2100-01-01']) {
      expect(readReportState(new URLSearchParams(address), TODAY).anchor, address).toBe(TODAY);
    }
    const range = readReportState(new URLSearchParams('jakso=vali&alku=1999-12-31&loppu=2100-01-01'), TODAY);
    expect(range.rangeFrom).toBe('');
    expect(range.rangeTo).toBe('');
    expect(isReportDate('2000-01-01')).toBe(true);
    expect(isReportDate('2099-12-31')).toBe(true);
    // A date field gives a half-typed year as a whole date.
    expect(isReportDate('0002-05-15')).toBe(false);
    expect(isReportDate('2026-02-30')).toBe(false);
  });

  it('writes only what differs from the defaults and reads it back the same', () => {
    expect(writeReportState(state({}), TODAY).toString()).toBe('');
    const chosen = state({ kind: 'year', anchor: '2025-01-01', clientId: 6, serviceId: 2 });
    const written = writeReportState(chosen, TODAY);
    expect(written.toString()).toBe('jakso=vuosi&pvm=2025-01-01&asiakas=6&palvelu=2');
    expect(readReportState(written, TODAY)).toEqual({ ...chosen });

    const range = state({ kind: 'range', rangeFrom: '2026-03-01', rangeTo: '2026-03-31' });
    expect(writeReportState(range, TODAY).toString()).toBe('jakso=vali&alku=2026-03-01&loppu=2026-03-31');
  });
});

describe('report periods', () => {
  it('gives the days of a week, a month and a year, across the turn of the year', () => {
    expect(periodOf(state({ kind: 'week', anchor: '2026-12-31' }))).toEqual({ from: '2026-12-28', to: '2027-01-03' });
    expect(periodOf(state({ kind: 'month', anchor: '2026-02-14' }))).toEqual({ from: '2026-02-01', to: '2026-02-28' });
    expect(periodOf(state({ kind: 'month', anchor: '2028-02-14' }))).toEqual({ from: '2028-02-01', to: '2028-02-29' });
    expect(periodOf(state({ kind: 'year', anchor: '2027-06-01' }))).toEqual({ from: '2027-01-01', to: '2027-12-31' });
  });

  it('compares with the period just before, of the same length', () => {
    expect(previousPeriod('week', { from: '2027-01-04', to: '2027-01-10' })).toEqual({ from: '2026-12-28', to: '2027-01-03' });
    expect(previousPeriod('month', { from: '2027-01-01', to: '2027-01-31' })).toEqual({ from: '2026-12-01', to: '2026-12-31' });
    expect(previousPeriod('month', { from: '2026-03-01', to: '2026-03-31' })).toEqual({ from: '2026-02-01', to: '2026-02-28' });
    expect(previousPeriod('year', { from: '2026-01-01', to: '2026-12-31' })).toEqual({ from: '2025-01-01', to: '2025-12-31' });
    const range = { from: '2026-03-01', to: '2026-03-31' };
    const before = previousPeriod('range', range);
    expect(before).toEqual({ from: '2026-01-29', to: '2026-02-28' });
    expect(daysInPeriod(before)).toBe(daysInPeriod(range));
  });

  it('accepts a free range of at most 366 days with both ends in order', () => {
    expect(rangeError('', '2026-03-01')).toBe('Valitse aikavälin alku- ja loppupäivä.');
    expect(rangeError('2026-03-02', '2026-03-01')).toBe('Alkupäivä ei voi olla loppupäivän jälkeen.');
    expect(rangeError('2024-01-01', '2024-12-31')).toBe('');
    expect(rangeError('2026-03-01', '2026-03-01')).toBe('');
    expect(rangeError('2025-01-01', '2026-01-02')).toBe('Aikaväli voi olla enintään 366 päivää.');
    expect(periodOf(state({ kind: 'range', rangeFrom: '2026-03-02', rangeTo: '2026-03-01' }))).toBeNull();
    expect(periodOf(state({ kind: 'range', rangeFrom: '2026-03-01', rangeTo: '2026-03-02' }))).toEqual({
      from: '2026-03-01',
      to: '2026-03-02',
    });
  });

  it('moves by a week, a month or a year and knows when today is shown', () => {
    expect(moveAnchor('week', '2026-12-31', 1)).toBe('2027-01-07');
    expect(moveAnchor('month', '2026-12-31', 1)).toBe('2027-01-01');
    expect(moveAnchor('month', '2027-01-15', -1)).toBe('2026-12-01');
    expect(moveAnchor('year', '2026-12-31', -1)).toBe('2025-01-01');
    expect(containsToday('week', '2026-12-13', TODAY)).toBe(true);
    expect(containsToday('week', '2026-12-14', TODAY)).toBe(false);
    expect(containsToday('month', '2026-12-31', TODAY)).toBe(true);
    expect(containsToday('year', '2026-01-01', TODAY)).toBe(true);
    expect(containsToday('range', TODAY, TODAY)).toBe(false);
  });

  it('names the periods in Finnish', () => {
    const week = { from: '2026-12-28', to: '2027-01-03' };
    expect(periodTitle('week', week)).toBe('vko 53 (28.12.2026–3.1.2027)');
    expect(shortPeriodTitle('week', week, false)).toBe('vko 53');
    expect(periodTitle('month', { from: '2026-12-01', to: '2026-12-31' })).toBe('Joulukuu 2026');
    expect(periodTitle('year', { from: '2026-01-01', to: '2026-12-31' })).toBe('Vuosi 2026');
    expect(periodTitle('range', { from: '2026-03-01', to: '2026-05-31' })).toBe('1.3.2026 – 31.5.2026');
    expect(shortPeriodTitle('range', week, true)).toBe('Edellinen jakso');
    expect(monthsOfYear('2026')).toHaveLength(12);
    expect(monthsOfYear('2026')[1]).toEqual({ from: '2026-02-01', to: '2026-02-28' });
  });
});
