// The state of the calendar lives in the address, so that every view has a direct address and
// survives a reload without any browser storage. Only ids, dates and choices are written there,
// never names. A value that does not parse is ignored.
import { isCalendarDate } from '../visits/visitTime';
import { parseRecordId } from '../directory/directoryRules';
import type { VisitStatus } from '../../types/visitRecord';
import { createEmptyCriteria } from './calendarRules';
import type { DatePreset, GroupBy, SearchCriteria } from './calendarRules';

export type CalendarView = 'week' | 'month' | 'year';

export interface CalendarState {
  view: CalendarView;
  /** A day of the browsed week or month. */
  anchor: string;
  /** The chosen day: opened in the month view, shown on a phone in the week view. */
  day: string | null;
  /** The visit whose details are open. */
  visitId: number | null;
  criteria: SearchCriteria;
  groupBy: GroupBy;
  /** The ids of the open result groups. */
  openGroups: number[];
}

const presetNames: Record<DatePreset, string> = {
  all: 'kaikki',
  past: 'menneet',
  upcoming: 'tulevat',
  today: 'tanaan',
  'this-week': 'tama-viikko',
  'this-month': 'tama-kuukausi',
  'month-year': 'kuukausi',
  range: 'aikavali',
};

const statusNames: Record<VisitStatus, string> = {
  planned: 'suunniteltu',
  completed: 'toteutunut',
  cancelled: 'peruttu',
};

function presetFromName(name: string | null): DatePreset | null {
  for (const [preset, text] of Object.entries(presetNames)) {
    if (text === name) {
      return preset as DatePreset;
    }
  }
  return null;
}

function statusFromName(name: string | null): VisitStatus | null {
  for (const [status, text] of Object.entries(statusNames)) {
    if (text === name) {
      return status as VisitStatus;
    }
  }
  return null;
}

function parseId(value: string | null): number | null {
  if (value === null) {
    return null;
  }
  return parseRecordId(value);
}

function parseDate(value: string | null): string | null {
  if (value !== null && isCalendarDate(value)) {
    return value;
  }
  return null;
}

function parseNumberInRange(value: string | null, lowest: number, highest: number): number | null {
  const id = parseId(value);
  if (id === null || id < lowest || id > highest) {
    return null;
  }
  return id;
}

export function readCalendarState(params: URLSearchParams, today: string): CalendarState {
  let view: CalendarView = 'week';
  if (params.get('nakyma') === 'kuukausi') {
    view = 'month';
  } else if (params.get('nakyma') === 'vuosi') {
    view = 'year';
  }
  let anchor = today;
  const shown = parseDate(params.get('pvm'));
  if (shown) {
    anchor = shown;
  }
  const criteria = createEmptyCriteria();
  criteria.datePreset = presetFromName(params.get('aika'));
  if (criteria.datePreset === 'month-year') {
    criteria.year = parseNumberInRange(params.get('vuosi'), 1900, 9999);
    criteria.month = parseNumberInRange(params.get('kk'), 1, 12);
  }
  if (criteria.datePreset === 'range') {
    criteria.from = parseDate(params.get('alku')) || '';
    criteria.to = parseDate(params.get('loppu')) || '';
  }
  criteria.clientId = parseId(params.get('asiakas'));
  criteria.serviceId = parseId(params.get('palvelu'));
  criteria.status = statusFromName(params.get('tila'));
  let groupBy: GroupBy = 'client';
  if (params.get('ryhma') === 'palvelu') {
    groupBy = 'service';
  }
  const openGroups: number[] = [];
  const openText = params.get('auki');
  if (openText) {
    for (const part of openText.split(',')) {
      const id = parseRecordId(part);
      if (id !== null && !openGroups.includes(id)) {
        openGroups.push(id);
      }
    }
  }
  return {
    view,
    anchor,
    day: parseDate(params.get('paiva')),
    visitId: parseId(params.get('kaynti')),
    criteria,
    groupBy,
    openGroups,
  };
}

/** The address parameters of a state. Defaults are left out, so the plain address is the week of today. */
export function writeCalendarState(state: CalendarState, today: string): URLSearchParams {
  const params = new URLSearchParams();
  if (state.view === 'month') {
    params.set('nakyma', 'kuukausi');
  } else if (state.view === 'year') {
    params.set('nakyma', 'vuosi');
  }
  if (state.anchor !== today) {
    params.set('pvm', state.anchor);
  }
  if (state.day) {
    params.set('paiva', state.day);
  }
  if (state.visitId !== null) {
    params.set('kaynti', String(state.visitId));
  }
  const criteria = state.criteria;
  if (criteria.datePreset !== null) {
    params.set('aika', presetNames[criteria.datePreset]);
  }
  if (criteria.datePreset === 'month-year') {
    if (criteria.year !== null) {
      params.set('vuosi', String(criteria.year));
    }
    if (criteria.month !== null) {
      params.set('kk', String(criteria.month));
    }
  }
  if (criteria.datePreset === 'range') {
    if (criteria.from) {
      params.set('alku', criteria.from);
    }
    if (criteria.to) {
      params.set('loppu', criteria.to);
    }
  }
  if (criteria.clientId !== null) {
    params.set('asiakas', String(criteria.clientId));
  }
  if (criteria.serviceId !== null) {
    params.set('palvelu', String(criteria.serviceId));
  }
  if (criteria.status !== null) {
    params.set('tila', statusNames[criteria.status]);
  }
  if (state.groupBy === 'service') {
    params.set('ryhma', 'palvelu');
  }
  if (state.openGroups.length > 0) {
    params.set('auki', state.openGroups.join(','));
  }
  return params;
}

/**
 * The address of the calendar to return to after a visit form, from the parameters the form
 * received. Only the calendar path is ever used, so a parameter cannot lead elsewhere.
 */
export function calendarReturnPath(returnParams: string | null): string {
  if (!returnParams) {
    return '/kaynnit';
  }
  // The calendar reads the parameters itself and ignores any value that does not parse.
  const text = new URLSearchParams(returnParams).toString();
  if (!text) {
    return '/kaynnit';
  }
  return `/kaynnit?${text}`;
}

/** The parameters of a link from the calendar to the visit form. */
export function visitFormLink(changes: Record<string, string>, current: URLSearchParams): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(changes)) {
    params.set(name, value);
  }
  const back = new URLSearchParams(current);
  back.delete('kaynti');
  params.set('palaa', back.toString());
  return `/luo-kaynti?${params.toString()}`;
}
