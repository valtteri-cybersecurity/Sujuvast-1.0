import {
  addMonths,
  firstOfMonth,
  formatDateRange,
  formatMonthTitle,
  formatWeekTitle,
  lastOfMonth,
  monthOf,
  weekStartOf,
} from '../calendar/calendarDates';
import { addDays, isCalendarDate } from '../visits/visitTime';

export type ReportPeriodKind = 'week' | 'month' | 'year' | 'range';

/** The longest free range in days, both ends included: the limit of the reporting engine. */
export const MAXIMUM_RANGE_DAYS = 366;

/** Everything the page shows, kept in the address so that Back and a reload keep it. */
export interface ReportState {
  kind: ReportPeriodKind;
  /** A day of the shown week, month or year. */
  anchor: string;
  /** The free range as typed; checked before use. */
  rangeFrom: string;
  rangeTo: string;
  clientId: number | null;
  serviceId: number | null;
}

/** An inclusive range of days. */
export interface ReportPeriod {
  from: string;
  to: string;
}

const KIND_PARAMS: Record<ReportPeriodKind, string> = {
  week: 'viikko',
  month: 'kuukausi',
  year: 'vuosi',
  range: 'vali',
};

function kindOfParam(value: string | null): ReportPeriodKind {
  if (value === 'viikko') {
    return 'week';
  }
  if (value === 'vuosi') {
    return 'year';
  }
  if (value === 'vali') {
    return 'range';
  }
  return 'month';
}

function idOfParam(value: string | null): number | null {
  if (value === null || value === '') {
    return null;
  }
  for (const character of value) {
    if (character < '0' || character > '9') {
      return null;
    }
  }
  const id = Number(value);
  if (!Number.isSafeInteger(id) || id <= 0) {
    return null;
  }
  return id;
}

/** The years a report can show; an address outside them falls back to the current period. */
export const FIRST_REPORT_YEAR = 2000;
export const LAST_REPORT_YEAR = 2099;

/** True for a real calendar day, YYYY-MM-DD, in a year that a report can show. */
export function isReportDate(value: string): boolean {
  if (!isCalendarDate(value)) {
    return false;
  }
  const year = Number(value.slice(0, 4));
  return year >= FIRST_REPORT_YEAR && year <= LAST_REPORT_YEAR;
}

function dateOfParam(value: string | null): string {
  if (value !== null && isReportDate(value)) {
    return value;
  }
  return '';
}

/** The state of the address; anything unknown or broken falls back to the current month. */
export function readReportState(params: URLSearchParams, today: string): ReportState {
  let anchor = dateOfParam(params.get('pvm'));
  if (!anchor) {
    anchor = today;
  }
  return {
    kind: kindOfParam(params.get('jakso')),
    anchor,
    rangeFrom: dateOfParam(params.get('alku')),
    rangeTo: dateOfParam(params.get('loppu')),
    clientId: idOfParam(params.get('asiakas')),
    serviceId: idOfParam(params.get('palvelu')),
  };
}

/** The address of a state; the defaults are left out. */
export function writeReportState(state: ReportState, today: string): URLSearchParams {
  const params = new URLSearchParams();
  if (state.kind !== 'month') {
    params.set('jakso', KIND_PARAMS[state.kind]);
  }
  if (state.kind === 'range') {
    if (state.rangeFrom) {
      params.set('alku', state.rangeFrom);
    }
    if (state.rangeTo) {
      params.set('loppu', state.rangeTo);
    }
  } else if (state.anchor !== today) {
    params.set('pvm', state.anchor);
  }
  if (state.clientId !== null) {
    params.set('asiakas', String(state.clientId));
  }
  if (state.serviceId !== null) {
    params.set('palvelu', String(state.serviceId));
  }
  return params;
}

/** Days from the first to the last, both included. */
export function daysInPeriod(period: ReportPeriod): number {
  const first = new Date(`${period.from}T00:00:00Z`).getTime();
  const last = new Date(`${period.to}T00:00:00Z`).getTime();
  return Math.round((last - first) / 86400000) + 1;
}

/** The fault of a free range in Finnish, or an empty text when it can be reported. */
export function rangeError(from: string, to: string): string {
  if (!from || !to) {
    return 'Valitse aikavälin alku- ja loppupäivä.';
  }
  if (from > to) {
    return 'Alkupäivä ei voi olla loppupäivän jälkeen.';
  }
  if (daysInPeriod({ from, to }) > MAXIMUM_RANGE_DAYS) {
    return `Aikaväli voi olla enintään ${MAXIMUM_RANGE_DAYS} päivää.`;
  }
  return '';
}

/** The days of a week, month or year, or of a valid free range; null for a range with a fault. */
export function periodOf(state: ReportState): ReportPeriod | null {
  if (state.kind === 'week') {
    const monday = weekStartOf(state.anchor);
    return { from: monday, to: addDays(monday, 6) };
  }
  if (state.kind === 'month') {
    const month = monthOf(state.anchor);
    return { from: firstOfMonth(month), to: lastOfMonth(month) };
  }
  if (state.kind === 'year') {
    const year = state.anchor.slice(0, 4);
    return { from: `${year}-01-01`, to: `${year}-12-31` };
  }
  if (rangeError(state.rangeFrom, state.rangeTo)) {
    return null;
  }
  return { from: state.rangeFrom, to: state.rangeTo };
}

/**
 * The period just before, for the comparison: the previous week, month or year, or a range of
 * the same length that ends the day before.
 */
export function previousPeriod(kind: ReportPeriodKind, period: ReportPeriod): ReportPeriod {
  if (kind === 'week') {
    return { from: addDays(period.from, -7), to: addDays(period.from, -1) };
  }
  if (kind === 'month') {
    const month = addMonths(monthOf(period.from), -1);
    return { from: firstOfMonth(month), to: lastOfMonth(month) };
  }
  if (kind === 'year') {
    const year = Number(period.from.slice(0, 4)) - 1;
    return { from: `${year}-01-01`, to: `${year}-12-31` };
  }
  const to = addDays(period.from, -1);
  return { from: addDays(to, 1 - daysInPeriod(period)), to };
}

/** The anchor moved by one week, month or year. */
export function moveAnchor(kind: ReportPeriodKind, anchor: string, steps: number): string {
  if (kind === 'week') {
    return addDays(anchor, 7 * steps);
  }
  if (kind === 'year') {
    const year = Number(anchor.slice(0, 4)) + steps;
    return `${String(year).padStart(4, '0')}-01-01`;
  }
  return firstOfMonth(addMonths(monthOf(anchor), steps));
}

/** True when the shown week, month or year contains today. */
export function containsToday(kind: ReportPeriodKind, anchor: string, today: string): boolean {
  if (kind === 'week') {
    return weekStartOf(anchor) === weekStartOf(today);
  }
  if (kind === 'month') {
    return monthOf(anchor) === monthOf(today);
  }
  if (kind === 'year') {
    return anchor.slice(0, 4) === today.slice(0, 4);
  }
  return false;
}

/** For example vko 50 (7.–13.12.2026), Joulukuu 2026, Vuosi 2026 or 1.3.2026 – 31.5.2026. */
export function periodTitle(kind: ReportPeriodKind, period: ReportPeriod): string {
  if (kind === 'week') {
    return formatWeekTitle(period.from);
  }
  if (kind === 'month') {
    return formatMonthTitle(monthOf(period.from));
  }
  if (kind === 'year') {
    return `Vuosi ${period.from.slice(0, 4)}`;
  }
  return formatDateRange(period.from, period.to);
}

/** The name of the previous period, for example Edellinen viikko. */
export function previousLabel(kind: ReportPeriodKind): string {
  if (kind === 'week') {
    return 'Edellinen viikko';
  }
  if (kind === 'month') {
    return 'Edellinen kuukausi';
  }
  if (kind === 'year') {
    return 'Edellinen vuosi';
  }
  return 'Edellinen jakso';
}

/** The twelve months of a year as periods, January first. */
export function monthsOfYear(year: string): ReportPeriod[] {
  const months: ReportPeriod[] = [];
  for (let index = 1; index <= 12; index += 1) {
    const month = `${year}-${String(index).padStart(2, '0')}`;
    months.push({ from: firstOfMonth(month), to: lastOfMonth(month) });
  }
  return months;
}

/** A short name for a bar, for example vko 50, Joulukuu 2026, 2026 or Valittu jakso. */
export function shortPeriodTitle(kind: ReportPeriodKind, period: ReportPeriod, isPrevious: boolean): string {
  if (kind === 'week') {
    return formatWeekTitle(period.from).split(' (')[0];
  }
  if (kind === 'month') {
    return formatMonthTitle(monthOf(period.from));
  }
  if (kind === 'year') {
    return period.from.slice(0, 4);
  }
  if (isPrevious) {
    return 'Edellinen jakso';
  }
  return 'Valittu jakso';
}
