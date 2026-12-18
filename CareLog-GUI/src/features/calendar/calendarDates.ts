// Calendar days as YYYY-MM-DD texts. The arithmetic runs on UTC midnights, so a change of the
// clocks in the visit zone (Europe/Helsinki) can never move a day. ISO weeks start on Monday.
import { addDays, isCalendarDate } from '../visits/visitTime';

const DAY_MS = 24 * 60 * 60 * 1000;

export const WEEKDAY_SHORT = ['Ma', 'Ti', 'Ke', 'To', 'Pe', 'La', 'Su'];

export const WEEKDAY_LONG = ['Maanantai', 'Tiistai', 'Keskiviikko', 'Torstai', 'Perjantai', 'Lauantai', 'Sunnuntai'];

export const MONTH_NAMES = [
  'Tammikuu',
  'Helmikuu',
  'Maaliskuu',
  'Huhtikuu',
  'Toukokuu',
  'Kesäkuu',
  'Heinäkuu',
  'Elokuu',
  'Syyskuu',
  'Lokakuu',
  'Marraskuu',
  'Joulukuu',
];

export interface IsoWeek {
  year: number;
  week: number;
}

function utcTime(date: string): number {
  return new Date(`${date}T00:00:00Z`).getTime();
}

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

/** 0 for Monday, 6 for Sunday. */
export function weekdayIndex(date: string): number {
  return (new Date(`${date}T00:00:00Z`).getUTCDay() + 6) % 7;
}

/** The Monday of the week of the day. */
export function weekStartOf(date: string): string {
  return addDays(date, -weekdayIndex(date));
}

/** The seven days of the week that starts on the given Monday. */
export function weekDays(monday: string): string[] {
  const days: string[] = [];
  for (let index = 0; index < 7; index += 1) {
    days.push(addDays(monday, index));
  }
  return days;
}

/** The ISO year and week of a day. A week belongs to the year of its Thursday. */
export function isoWeekOf(date: string): IsoWeek {
  const monday = weekStartOf(date);
  const thursday = addDays(monday, 3);
  const year = Number(thursday.slice(0, 4));
  const firstMonday = weekStartOf(`${year}-01-04`);
  const week = 1 + Math.round((utcTime(monday) - utcTime(firstMonday)) / (7 * DAY_MS));
  return { year, week };
}

/** 52 or 53. The week of 28 December is always the last week of its year. */
export function isoWeeksInYear(year: number): number {
  return isoWeekOf(`${year}-12-28`).week;
}

/** The Monday of an ISO week, or null when the year has no such week. */
export function mondayOfIsoWeek(year: number, week: number): string | null {
  if (!Number.isInteger(year) || !Number.isInteger(week) || year < 1900 || year > 9999) {
    return null;
  }
  if (week < 1 || week > isoWeeksInYear(year)) {
    return null;
  }
  return addDays(weekStartOf(`${year}-01-04`), (week - 1) * 7);
}

/** True for a month written as YYYY-MM. */
export function isMonthText(value: string): boolean {
  return isCalendarDate(`${value}-01`);
}

/** The month of a day as YYYY-MM. */
export function monthOf(date: string): string {
  return date.slice(0, 7);
}

export function firstOfMonth(month: string): string {
  return `${month}-01`;
}

/** The month moved by whole months, for example 2026-12 and 1 give 2027-01. */
export function addMonths(month: string, months: number): string {
  const year = Number(month.slice(0, 4));
  const monthIndex = Number(month.slice(5, 7)) - 1 + months;
  const movedYear = year + Math.floor(monthIndex / 12);
  const movedMonth = ((monthIndex % 12) + 12) % 12;
  return `${movedYear}-${pad(movedMonth + 1)}`;
}

export function lastOfMonth(month: string): string {
  return addDays(firstOfMonth(addMonths(month, 1)), -1);
}

/**
 * The weeks shown by a month grid: from the Monday on or before the first day of the month to
 * the Sunday on or after its last day.
 */
export function monthGridWeeks(month: string): string[][] {
  const weeks: string[][] = [];
  const last = lastOfMonth(month);
  let monday = weekStartOf(firstOfMonth(month));
  while (monday <= last) {
    weeks.push(weekDays(monday));
    monday = addDays(monday, 7);
  }
  return weeks;
}

function dayNumber(date: string): number {
  return Number(date.slice(8, 10));
}

function monthNumber(date: string): number {
  return Number(date.slice(5, 7));
}

/** For example 3.2. */
export function formatDayMonth(date: string): string {
  return `${dayNumber(date)}.${monthNumber(date)}.`;
}

/** For example 3.2.2025. */
export function formatFullDate(date: string): string {
  return `${formatDayMonth(date)}${date.slice(0, 4)}`;
}

/** For example Ke 5.2. */
export function formatWeekdayDate(date: string): string {
  return `${WEEKDAY_SHORT[weekdayIndex(date)]} ${formatDayMonth(date)}`;
}

/** For example 3.–9.2.2025, 27.1.–2.2.2025 or 28.12.2026–3.1.2027. */
export function formatWeekRange(monday: string): string {
  const sunday = addDays(monday, 6);
  if (monday.slice(0, 4) !== sunday.slice(0, 4)) {
    return `${formatFullDate(monday)}–${formatFullDate(sunday)}`;
  }
  if (monthOf(monday) !== monthOf(sunday)) {
    return `${formatDayMonth(monday)}–${formatFullDate(sunday)}`;
  }
  return `${dayNumber(monday)}.–${formatFullDate(sunday)}`;
}

/** For example vko 6 (3.–9.2.2025). */
export function formatWeekTitle(monday: string): string {
  return `vko ${isoWeekOf(monday).week} (${formatWeekRange(monday)})`;
}

/** For example 3.2.2025 – 9.2.2025. */
export function formatDateRange(from: string, to: string): string {
  return `${formatFullDate(from)} – ${formatFullDate(to)}`;
}

/** For example Joulukuu 2026. */
export function formatMonthTitle(month: string): string {
  return `${MONTH_NAMES[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`;
}
