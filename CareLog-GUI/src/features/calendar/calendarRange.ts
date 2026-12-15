// The days whose visits a calendar view or a visit search needs. A source that loads visits by
// period loads only these, so a search without an end is limited to a year from its other end.
import { addDays, daysBetween } from '../visits/visitTime';
import { firstOfMonth, lastOfMonth, monthGridWeeks, monthOf, weekStartOf } from './calendarDates';
import { countCriteria, dateRangeOf } from './calendarRules';
import type { CalendarState } from './calendarState';

/** How many days a search reaches from its one end, or from today when it has none. */
export const SEARCH_REACH_DAYS = 365;
/** The most days after the first day of a search: three backend periods of 366 days. */
export const SEARCH_MAXIMUM_SPAN_DAYS = 3 * 366 - 1;

export interface LoadRange {
  /** YYYY-MM-DD, both included. */
  from: string;
  to: string;
  /** True when the search asked for more days than these: the view says which days it covers. */
  isLimited: boolean;
}

/** The days a search needs, with an open end limited to SEARCH_REACH_DAYS. */
function searchRange(state: CalendarState, today: string): LoadRange {
  const range = dateRangeOf(state.criteria, today);
  if (range === null) {
    return { from: addDays(today, -SEARCH_REACH_DAYS), to: addDays(today, SEARCH_REACH_DAYS), isLimited: true };
  }
  if (range.from !== null && range.to !== null) {
    // Ends typed the wrong way round still cover the same days; no visit matches them anyway.
    let from = range.from;
    let to = range.to;
    if (from > to) {
      from = range.to;
      to = range.from;
    }
    if (daysBetween(from, to) > SEARCH_MAXIMUM_SPAN_DAYS) {
      return { from, to: addDays(from, SEARCH_MAXIMUM_SPAN_DAYS), isLimited: true };
    }
    return { from, to, isLimited: false };
  }
  if (range.from !== null) {
    return { from: range.from, to: addDays(range.from, SEARCH_REACH_DAYS), isLimited: true };
  }
  if (range.to !== null) {
    return { from: addDays(range.to, -SEARCH_REACH_DAYS), to: range.to, isLimited: true };
  }
  return { from: addDays(today, -SEARCH_REACH_DAYS), to: addDays(today, SEARCH_REACH_DAYS), isLimited: true };
}

/**
 * The days the shown view needs: the week, the whole month grid with the days of the next and
 * previous months it shows, the year, or the days of the search.
 */
export function loadRangeOf(state: CalendarState, today: string): LoadRange {
  if (countCriteria(state.criteria) > 0) {
    return searchRange(state, today);
  }
  if (state.view === 'month') {
    const month = monthOf(state.anchor);
    const weeks = monthGridWeeks(month);
    if (weeks.length === 0) {
      return { from: firstOfMonth(month), to: lastOfMonth(month), isLimited: false };
    }
    const lastWeek = weeks[weeks.length - 1];
    return { from: weeks[0][0], to: lastWeek[lastWeek.length - 1], isLimited: false };
  }
  if (state.view === 'year') {
    const year = state.anchor.slice(0, 4);
    return { from: `${year}-01-01`, to: `${year}-12-31`, isLimited: false };
  }
  const monday = weekStartOf(state.anchor);
  return { from: monday, to: addDays(monday, 6), isLimited: false };
}
