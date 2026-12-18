// Rules of the calendar and the visit search. The day of a visit follows the backend
// (carelog/services/planning.py get_visit_day): a completed visit belongs to the day it was done
// and any other visit to its planned day, both in the visit zone Europe/Helsinki.
import { calculateFinancialResultCents } from '../home/financialResult';
import { compareNames, matchesSearch } from '../directory/directoryRules';
import { calculateResultCents, decimalInCents, formatDuration } from '../visits/visitRules';
import { addDays, dateInVisitZone, isCalendarDate, timeInVisitZone } from '../visits/visitTime';
import type { CalendarName, CalendarOptions, VisitRecord, VisitStatus } from '../../types/visitRecord';
import { firstOfMonth, lastOfMonth, monthOf, weekStartOf } from './calendarDates';

export const STATUS_LABELS: Record<VisitStatus, string> = {
  planned: 'Suunniteltu',
  completed: 'Toteutunut',
  cancelled: 'Peruttu',
};

function validInstant(value: string | null): Date | null {
  if (!value) {
    return null;
  }
  const instant = new Date(value);
  if (Number.isNaN(instant.getTime())) {
    return null;
  }
  return instant;
}

/** The calendar day of a visit, or null when it has none (a visit planned only for a week). */
export function visitDay(visit: VisitRecord): string | null {
  if (visit.status === 'completed') {
    // The day the backend gives a completed visit comes first, as its date search uses it too.
    if (visit.completedDate && isCalendarDate(visit.completedDate)) {
      return visit.completedDate;
    }
    const started = validInstant(visit.startedAt);
    if (started) {
      return dateInVisitZone(started);
    }
    return null;
  }
  if (visit.plannedDate && isCalendarDate(visit.plannedDate)) {
    return visit.plannedDate;
  }
  const planned = validInstant(visit.plannedAt);
  if (planned) {
    return dateInVisitZone(planned);
  }
  return null;
}

/** The Monday of the planned week of a visit planned without a day, or null. */
export function plannedWeekStart(visit: VisitRecord): string | null {
  if (visit.status === 'completed' || visitDay(visit) !== null) {
    return null;
  }
  if (!visit.plannedWeek || !isCalendarDate(visit.plannedWeek)) {
    return null;
  }
  return weekStartOf(visit.plannedWeek);
}

/** The start of a visit: the actual start of a completed visit, otherwise the planned time. */
export function visitStart(visit: VisitRecord): Date | null {
  if (visit.status === 'completed') {
    return validInstant(visit.startedAt);
  }
  return validInstant(visit.plannedAt);
}

/** The end of a visit: the actual end, or the planned time plus the planned length. */
export function visitEnd(visit: VisitRecord): Date | null {
  if (visit.status === 'completed') {
    return validInstant(visit.endedAt);
  }
  const start = validInstant(visit.plannedAt);
  if (!start || visit.plannedDurationMinutes === null || visit.plannedDurationMinutes <= 0) {
    return null;
  }
  return new Date(start.getTime() + visit.plannedDurationMinutes * 60000);
}

/** For example 09:00 – 10:00, or an empty text when no time is known. */
export function visitTimeText(visit: VisitRecord): string {
  const start = visitStart(visit);
  if (!start) {
    return '';
  }
  const end = visitEnd(visit);
  if (!end) {
    return timeInVisitZone(start);
  }
  return `${timeInVisitZone(start)} – ${timeInVisitZone(end)}`;
}

/** The actual length of a completed visit in minutes, or null when it is not known. */
export function completedMinutes(visit: VisitRecord): number | null {
  const start = validInstant(visit.startedAt);
  const end = validInstant(visit.endedAt);
  if (!start || !end) {
    return null;
  }
  const minutes = Math.round((end.getTime() - start.getTime()) / 60000);
  if (minutes <= 0) {
    return null;
  }
  return minutes;
}

/** The value of a completed visit in cents: hourly price times the actual hours, or null. */
export function visitIncomeCents(visit: VisitRecord): number | null {
  if (visit.status !== 'completed') {
    return null;
  }
  return calculateResultCents(visit.price, completedMinutes(visit));
}

function sortKey(visit: VisitRecord): string {
  let day = visitDay(visit);
  if (!day) {
    day = plannedWeekStart(visit) || '';
  }
  let time = '';
  const start = visitStart(visit);
  if (start) {
    time = start.toISOString();
  }
  return `${day}|${time}`;
}

/** The visits in time order, the earliest first; visits without a time first within their day. */
export function sortByTime(visits: VisitRecord[]): VisitRecord[] {
  const sorted = [...visits];
  sorted.sort(compareByTime);
  return sorted;
}

function compareByTime(first: VisitRecord, second: VisitRecord): number {
  const firstKey = sortKey(first);
  const secondKey = sortKey(second);
  if (firstKey < secondKey) {
    return -1;
  }
  if (firstKey > secondKey) {
    return 1;
  }
  return first.id - second.id;
}

/** Each visit once, by its id, so that nothing is counted twice when weeks are combined. */
export function uniqueVisits(visits: VisitRecord[]): VisitRecord[] {
  const seen = new Set<number>();
  const unique: VisitRecord[] = [];
  for (const visit of visits) {
    if (!seen.has(visit.id)) {
      seen.add(visit.id);
      unique.push(visit);
    }
  }
  return unique;
}

/** The visits of one day in time order. */
export function visitsOnDay(visits: VisitRecord[], day: string): VisitRecord[] {
  const found: VisitRecord[] = [];
  for (const visit of uniqueVisits(visits)) {
    if (visitDay(visit) === day) {
      found.push(visit);
    }
  }
  return sortByTime(found);
}

/** An inclusive range of days; a null end is open. */
export interface DateRange {
  from: string | null;
  to: string | null;
}

/**
 * The backend date filter (select_client_visits): both ends are included. A visit planned only
 * for a week matches when any day of that week is in the range. A visit without a day or a week
 * does not match a date filter.
 */
export function matchesDateRange(visit: VisitRecord, range: DateRange): boolean {
  const day = visitDay(visit);
  if (day) {
    if (range.from !== null && day < range.from) {
      return false;
    }
    if (range.to !== null && day > range.to) {
      return false;
    }
    return true;
  }
  const monday = plannedWeekStart(visit);
  if (!monday) {
    return range.from === null && range.to === null;
  }
  if (range.from !== null && addDays(monday, 6) < range.from) {
    return false;
  }
  if (range.to !== null && monday > range.to) {
    return false;
  }
  return true;
}

/** The visits planned only for the week that starts on the given Monday. */
export function weekOnlyVisits(visits: VisitRecord[], monday: string): VisitRecord[] {
  const found: VisitRecord[] = [];
  for (const visit of uniqueVisits(visits)) {
    if (plannedWeekStart(visit) === monday) {
      found.push(visit);
    }
  }
  return sortByTime(found);
}

/** The visits planned only for a week that overlaps the range, in time order. */
export function weekOnlyVisitsInRange(visits: VisitRecord[], from: string, to: string): VisitRecord[] {
  const found: VisitRecord[] = [];
  for (const visit of uniqueVisits(visits)) {
    if (plannedWeekStart(visit) && matchesDateRange(visit, { from, to })) {
      found.push(visit);
    }
  }
  return sortByTime(found);
}

/** Every visit of a period once: the visits of its days and the week-only visits of its weeks. */
export function visitsInPeriod(visits: VisitRecord[], from: string, to: string): VisitRecord[] {
  const found: VisitRecord[] = [];
  for (const visit of uniqueVisits(visits)) {
    if (matchesDateRange(visit, { from, to })) {
      found.push(visit);
    }
  }
  return sortByTime(found);
}

/** A planned visit can be marked completed once its day or its week has come. */
export function canComplete(visit: VisitRecord, today: string): boolean {
  if (visit.status !== 'planned') {
    return false;
  }
  const day = visitDay(visit);
  if (day) {
    return day <= today;
  }
  const monday = plannedWeekStart(visit);
  return monday !== null && monday <= today;
}

// Search

export type DatePreset =
  | 'all'
  | 'past'
  | 'upcoming'
  | 'today'
  | 'this-week'
  | 'this-month'
  | 'month-year'
  | 'range';

export interface SearchCriteria {
  /** Null: no date criterion. */
  datePreset: DatePreset | null;
  /** The year of month-year. */
  year: number | null;
  /** 1–12 for one month of month-year, or null for the whole year. */
  month: number | null;
  /** The ends of range as YYYY-MM-DD; an empty end is open. */
  from: string;
  to: string;
  clientId: number | null;
  serviceId: number | null;
  status: VisitStatus | null;
}

export function createEmptyCriteria(): SearchCriteria {
  return {
    datePreset: null,
    year: null,
    month: null,
    from: '',
    to: '',
    clientId: null,
    serviceId: null,
    status: null,
  };
}

/** How many search criteria are chosen. Any chosen criterion turns the calendar into a search. */
export function countCriteria(criteria: SearchCriteria): number {
  let count = 0;
  if (criteria.datePreset !== null) {
    count += 1;
  }
  if (criteria.clientId !== null) {
    count += 1;
  }
  if (criteria.serviceId !== null) {
    count += 1;
  }
  if (criteria.status !== null) {
    count += 1;
  }
  return count;
}

/**
 * The days of a date criterion, or null when it does not limit the days. Menneet ends
 * yesterday and Tulevat starts today, so every day belongs to exactly one of them.
 */
export function dateRangeOf(criteria: SearchCriteria, today: string): DateRange | null {
  const preset = criteria.datePreset;
  if (preset === 'past') {
    return { from: null, to: addDays(today, -1) };
  }
  if (preset === 'upcoming') {
    return { from: today, to: null };
  }
  if (preset === 'today') {
    return { from: today, to: today };
  }
  if (preset === 'this-week') {
    const monday = weekStartOf(today);
    return { from: monday, to: addDays(monday, 6) };
  }
  if (preset === 'this-month') {
    return { from: firstOfMonth(monthOf(today)), to: lastOfMonth(monthOf(today)) };
  }
  if (preset === 'month-year') {
    let year = Number(today.slice(0, 4));
    if (criteria.year !== null) {
      year = criteria.year;
    }
    if (criteria.month === null) {
      return { from: `${year}-01-01`, to: `${year}-12-31` };
    }
    const month = `${year}-${String(criteria.month).padStart(2, '0')}`;
    return { from: firstOfMonth(month), to: lastOfMonth(month) };
  }
  if (preset === 'range') {
    let from: string | null = null;
    let to: string | null = null;
    if (isCalendarDate(criteria.from)) {
      from = criteria.from;
    }
    if (isCalendarDate(criteria.to)) {
      to = criteria.to;
    }
    if (from === null && to === null) {
      return null;
    }
    return { from, to };
  }
  return null;
}

/** True when the visit matches every chosen criterion. */
export function matchesCriteria(visit: VisitRecord, criteria: SearchCriteria, today: string): boolean {
  if (criteria.clientId !== null && visit.clientId !== criteria.clientId) {
    return false;
  }
  if (criteria.serviceId !== null && visit.serviceId !== criteria.serviceId) {
    return false;
  }
  if (criteria.status !== null && visit.status !== criteria.status) {
    return false;
  }
  const range = dateRangeOf(criteria, today);
  if (range && !matchesDateRange(visit, range)) {
    return false;
  }
  return true;
}

/** Every visit of the data source that matches the criteria, each once, the newest first. */
export function searchVisits(visits: VisitRecord[], criteria: SearchCriteria, today: string): VisitRecord[] {
  const found: VisitRecord[] = [];
  for (const visit of uniqueVisits(visits)) {
    if (matchesCriteria(visit, criteria, today)) {
      found.push(visit);
    }
  }
  const sorted = sortByTime(found);
  sorted.reverse();
  return sorted;
}

/** The names that match the typed text, in the order given. */
export function filterNames(names: CalendarName[], query: string): CalendarName[] {
  const found: CalendarName[] = [];
  for (const name of names) {
    if (matchesSearch([name.name], query)) {
      found.push(name);
    }
  }
  return found;
}

/** The names in Finnish alphabetical order; equal names keep the order of their ids. */
export function sortNames(names: CalendarName[]): CalendarName[] {
  const sorted = [...names];
  sorted.sort(compareCalendarNames);
  return sorted;
}

function compareCalendarNames(first: CalendarName, second: CalendarName): number {
  const byName = compareNames(first.name, second.name);
  if (byName !== 0) {
    return byName;
  }
  return first.id - second.id;
}

export function findName(names: CalendarName[], id: number): CalendarName | null {
  for (const name of names) {
    if (name.id === id) {
      return name;
    }
  }
  return null;
}

/** The name of a client or service, or a neutral text when it is not known. */
export function nameOf(names: CalendarName[], id: number, unknown: string): string {
  const found = findName(names, id);
  if (found) {
    return found.name;
  }
  return unknown;
}

// Totals

export interface VisitTotals {
  visitCount: number;
  clientCount: number;
  completedCount: number;
  plannedCount: number;
  cancelledCount: number;
  /** Known actual minutes of the completed visits. */
  completedMinutes: number;
  /** Known planned minutes of the planned visits: an estimate. */
  plannedMinutes: number;
  /** Hundredths of a kilometre driven on the completed visits with a recorded trip. */
  completedDistance: number;
  /** Null when a completed visit has no price or no known length. */
  incomeCents: number | null;
  /** Null when the expenses of a completed visit are not known. */
  expensesCents: number | null;
  /** Income minus expenses, or null when either is not known. */
  resultCents: number | null;
}

/**
 * The totals of a set of visits. Work time, kilometres, income and result count only completed
 * visits; planned minutes are an estimate of their own, and a cancelled visit is never counted
 * as completed. A missing price or unknown expenses leave the result unknown; nothing is guessed.
 */
export function calculateTotals(visits: VisitRecord[]): VisitTotals {
  const unique = uniqueVisits(visits);
  const clients = new Set<number>();
  const totals: VisitTotals = {
    visitCount: unique.length,
    clientCount: 0,
    completedCount: 0,
    plannedCount: 0,
    cancelledCount: 0,
    completedMinutes: 0,
    plannedMinutes: 0,
    completedDistance: 0,
    incomeCents: 0,
    expensesCents: 0,
    resultCents: null,
  };
  let incomeKnown = true;
  let expensesKnown = true;
  let income = 0;
  let expenses = 0;
  for (const visit of unique) {
    clients.add(visit.clientId);
    if (visit.status === 'planned') {
      totals.plannedCount += 1;
      if (visit.plannedDurationMinutes !== null && visit.plannedDurationMinutes > 0) {
        totals.plannedMinutes += visit.plannedDurationMinutes;
      }
      continue;
    }
    if (visit.status === 'cancelled') {
      totals.cancelledCount += 1;
      continue;
    }
    totals.completedCount += 1;
    const minutes = completedMinutes(visit);
    if (minutes !== null) {
      totals.completedMinutes += minutes;
    }
    if (visit.distanceKm !== null) {
      const hundredths = decimalInCents(visit.distanceKm);
      if (hundredths !== null) {
        totals.completedDistance += hundredths;
      }
    }
    const value = visitIncomeCents(visit);
    if (value === null) {
      incomeKnown = false;
    } else {
      income += value;
    }
    if (visit.expensesCents === null) {
      expensesKnown = false;
    } else {
      expenses += visit.expensesCents;
    }
  }
  totals.clientCount = clients.size;
  totals.incomeCents = null;
  if (incomeKnown) {
    totals.incomeCents = income;
  }
  totals.expensesCents = null;
  if (expensesKnown) {
    totals.expensesCents = expenses;
  }
  totals.resultCents = calculateFinancialResultCents(totals.incomeCents, totals.expensesCents);
  return totals;
}

const DISTANCE_FORMAT = new Intl.NumberFormat('fi-FI', { maximumFractionDigits: 1 });

export interface MonthTotals {
  /** For example 2026-12. */
  month: string;
  totals: VisitTotals;
}

/**
 * The totals of each month of a year, January first. Each month counts the same visits as its
 * month view summary, so a visit of 31.12.2026 belongs to December 2026 although its ISO week
 * is week 53. A month without visits has zero figures.
 */
export function yearMonthTotals(visits: VisitRecord[], year: number): MonthTotals[] {
  const months: MonthTotals[] = [];
  for (let index = 1; index <= 12; index += 1) {
    const month = `${String(year).padStart(4, '0')}-${String(index).padStart(2, '0')}`;
    const found = visitsInPeriod(visits, firstOfMonth(month), lastOfMonth(month));
    months.push({ month, totals: calculateTotals(found) });
  }
  return months;
}

/** For example 142 km or 12,4 km. */
export function formatDistance(hundredths: number): string {
  return `${DISTANCE_FORMAT.format(hundredths / 100)} km`;
}

/** For example 8 h 30 min, or 0 min. */
export function formatMinutes(minutes: number): string {
  return formatDuration(minutes);
}

// Groups

export type GroupBy = 'client' | 'service';

export interface VisitGroup {
  /** The id of the client or service: two clients with the same name stay apart. */
  id: number;
  name: string;
  archived: boolean;
  visits: VisitRecord[];
  totals: VisitTotals;
}

/** The visits grouped by the id of their client or service, the groups by name. */
export function groupVisits(visits: VisitRecord[], groupBy: GroupBy, options: CalendarOptions): VisitGroup[] {
  let names = options.clients;
  if (groupBy === 'service') {
    names = options.services;
  }
  const byId = new Map<number, VisitRecord[]>();
  const order: number[] = [];
  for (const visit of uniqueVisits(visits)) {
    let id = visit.clientId;
    if (groupBy === 'service') {
      id = visit.serviceId;
    }
    let list = byId.get(id);
    if (!list) {
      list = [];
      byId.set(id, list);
      order.push(id);
    }
    list.push(visit);
  }
  const groups: VisitGroup[] = [];
  for (const id of order) {
    const found = findName(names, id);
    let name = 'Tuntematon';
    let archived = false;
    if (found) {
      name = found.name;
      archived = found.archived;
    }
    const groupVisitList = byId.get(id) || [];
    groups.push({ id, name, archived, visits: groupVisitList, totals: calculateTotals(groupVisitList) });
  }
  groups.sort(compareGroups);
  return groups;
}

function compareGroups(first: VisitGroup, second: VisitGroup): number {
  const byName = compareNames(first.name, second.name);
  if (byName !== 0) {
    return byName;
  }
  return first.id - second.id;
}
