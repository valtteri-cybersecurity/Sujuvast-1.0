// Texts and actions that every calendar view shows the same way for one visit.
import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { formatFullDate, formatWeekRange, formatWeekdayDate, isoWeekOf } from './calendarDates';
import { STATUS_LABELS, findName, plannedWeekStart, visitDay, visitTimeText } from './calendarRules';

/**
 * What the user can do with a visit. edit, cancel and remove are null when the data source
 * cannot change, cancel or delete visits.
 */
export interface VisitActions {
  open: (visit: VisitRecord) => void;
  edit: ((visit: VisitRecord) => void) | null;
  copy: (visit: VisitRecord) => void;
  complete: (visit: VisitRecord) => void;
  cancel: ((visit: VisitRecord) => void) | null;
  remove: ((visit: VisitRecord) => void) | null;
}

export function clientLabel(visit: VisitRecord, options: CalendarOptions): string {
  const found = findName(options.clients, visit.clientId);
  if (!found) {
    return 'Tuntematon asiakas';
  }
  return found.name;
}

export function serviceLabel(visit: VisitRecord, options: CalendarOptions): string {
  const found = findName(options.services, visit.serviceId);
  if (!found) {
    return 'Tuntematon palvelu';
  }
  return found.name;
}

export function statusLabel(visit: VisitRecord): string {
  return STATUS_LABELS[visit.status];
}

/** For example Ke 9.12.2026, vko 50 (7.–13.12.2026) for a week-only visit, or Ei päivää. */
export function dayLabel(visit: VisitRecord): string {
  const day = visitDay(visit);
  if (day) {
    return `${formatWeekdayDate(day)}${day.slice(0, 4)}`;
  }
  const monday = plannedWeekStart(visit);
  if (monday) {
    return `vko ${isoWeekOf(monday).week} (${formatWeekRange(monday)})`;
  }
  return 'Ei päivää';
}

/** The time of a visit, or a text saying that none is known. */
export function timeLabel(visit: VisitRecord): string {
  const text = visitTimeText(visit);
  if (!text) {
    return 'Ei kellonaikaa';
  }
  return text;
}

/** Names a visit for the label of an icon button, for example Pena Esimerkki, Ke 9.12.2026 10:00. */
export function visitName(visit: VisitRecord, options: CalendarOptions): string {
  const parts = [clientLabel(visit, options), serviceLabel(visit, options), dayLabel(visit)];
  const time = visitTimeText(visit);
  if (time) {
    parts.push(time);
  }
  return parts.join(', ');
}

/** A short date for the result rows, for example 9.12.2026. */
export function shortDayLabel(visit: VisitRecord): string {
  const day = visitDay(visit);
  if (day) {
    return formatFullDate(day);
  }
  return dayLabel(visit);
}
