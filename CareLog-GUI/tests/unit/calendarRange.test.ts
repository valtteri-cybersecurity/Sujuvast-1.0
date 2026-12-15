import { describe, expect, it } from 'vitest';
import { loadRangeOf } from '../../src/features/calendar/calendarRange';
import { readCalendarState } from '../../src/features/calendar/calendarState';

const TODAY = '2026-12-12';

function rangeOf(address: string) {
  return loadRangeOf(readCalendarState(new URLSearchParams(address), TODAY), TODAY);
}

describe('loadRangeOf', () => {
  it('gives the shown week from Monday to Sunday', () => {
    expect(rangeOf('pvm=2026-12-16')).toEqual({ from: '2026-12-14', to: '2026-12-20', isLimited: false });
  });

  it('gives the whole month grid across the turn of the year', () => {
    expect(rangeOf('nakyma=kuukausi&pvm=2026-12-12')).toEqual({ from: '2026-11-30', to: '2027-01-03', isLimited: false });
    expect(rangeOf('nakyma=kuukausi&pvm=2027-01-20')).toEqual({ from: '2026-12-28', to: '2027-01-31', isLimited: false });
  });

  it('gives the whole year, a leap year included', () => {
    expect(rangeOf('nakyma=vuosi&pvm=2028-02-29')).toEqual({ from: '2028-01-01', to: '2028-12-31', isLimited: false });
  });

  it('limits a search without dates to a year around today', () => {
    expect(rangeOf('asiakas=4')).toEqual({ from: '2025-12-12', to: '2027-12-12', isLimited: true });
  });

  it('orders reversed ends and limits a very long search to three backend periods', () => {
    expect(rangeOf('aika=aikavali&alku=2026-12-20&loppu=2026-12-14')).toEqual({
      from: '2026-12-14',
      to: '2026-12-20',
      isLimited: false,
    });
    expect(rangeOf('aika=aikavali&alku=2020-01-01&loppu=2026-12-31')).toEqual({
      from: '2020-01-01',
      to: '2023-01-02',
      isLimited: true,
    });
    expect(rangeOf('aika=kuukausi&vuosi=9999')).toEqual({ from: '9999-01-01', to: '9999-12-31', isLimited: false });
  });
});
