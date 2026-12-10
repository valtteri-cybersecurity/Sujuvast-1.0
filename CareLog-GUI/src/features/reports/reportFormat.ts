import { formatDistance, formatMinutes } from '../calendar/calendarRules';
import { formatEuros } from '../visits/visitRules';
import type { ReportFigures } from './reportGateway';

/** The measures a figure or a bar can show. */
export type ReportMeasure = 'visits' | 'minutes' | 'distance' | 'value';

/** The value of a measure as a number, for the bars and the differences. */
export function measureValue(figures: ReportFigures, measure: ReportMeasure): number {
  if (measure === 'visits') {
    return figures.completedVisitCount;
  }
  if (measure === 'minutes') {
    return figures.completedMinutes;
  }
  if (measure === 'distance') {
    return figures.distanceHundredths;
  }
  return figures.serviceValueCents;
}

/** A value of a measure as text, for example 12, 8 h 30 min, 142 km or 1 234,50 €. */
export function formatMeasure(measure: ReportMeasure, value: number): string {
  if (measure === 'visits') {
    return String(value);
  }
  if (measure === 'minutes') {
    return formatMinutes(value);
  }
  if (measure === 'distance') {
    return formatDistance(value);
  }
  return formatEuros(value);
}

/**
 * How many completed visits are missing from a measure, so that its figure is only a part. A
 * visit count is never partial.
 */
export function missingFromMeasure(figures: ReportFigures, measure: ReportMeasure): number {
  if (measure === 'minutes') {
    return figures.completedVisitsWithoutDuration;
  }
  if (measure === 'distance') {
    return figures.completedVisitsWithoutDistance;
  }
  if (measure === 'value') {
    return figures.completedVisitsWithoutValue;
  }
  return 0;
}

/** A change as text with its sign, for example +3, −45 min or ei muutosta. */
export function formatChange(measure: ReportMeasure, change: number): string {
  if (change === 0) {
    return 'ei muutosta';
  }
  let sign = '+';
  if (change < 0) {
    sign = '−';
  }
  return `${sign}${formatMeasure(measure, Math.abs(change))}`;
}

/**
 * Service value minus expenses in cents, or null when it cannot be known: the expenses are not
 * known for the report, or a completed visit has no value. Never a bookkeeping result.
 */
export function valueMinusExpenses(figures: ReportFigures): number | null {
  if (figures.expenses.kind !== 'known' || figures.completedVisitsWithoutValue > 0) {
    return null;
  }
  return figures.serviceValueCents - figures.expenses.totalCents;
}

/** The expenses in cents, or null when they are not known for the report. */
export function knownExpenses(figures: ReportFigures): number | null {
  if (figures.expenses.kind !== 'known') {
    return null;
  }
  return figures.expenses.totalCents;
}

/** For example 1 käynti or 3 käyntiä, in the partitive after a number. */
export function visitWord(count: number): string {
  if (count === 1) {
    return '1 käynti';
  }
  return `${count} käyntiä`;
}

/** The relative pronoun after a number of visits: 1 käynti, jolta; 3 käyntiä, joilta. */
function fromWhich(count: number): string {
  if (count === 1) {
    return 'jolta';
  }
  return 'joilta';
}

/**
 * The notes on missing data, so that a partial figure is never read as complete. Empty when
 * nothing is missing.
 */
export function missingDataNotes(figures: ReportFigures): string[] {
  const notes: string[] = [];
  const withoutDuration = figures.completedVisitsWithoutDuration;
  if (withoutDuration > 0) {
    notes.push(`Työajasta puuttuu ${visitWord(withoutDuration)}, ${fromWhich(withoutDuration)} ei ole kestoa.`);
  }
  const withoutDistance = figures.completedVisitsWithoutDistance;
  if (withoutDistance > 0) {
    notes.push(`Kilometreistä puuttuu ${visitWord(withoutDistance)}, ${fromWhich(withoutDistance)} ei ole matkaa.`);
  }
  const withoutValue = figures.completedVisitsWithoutValue;
  if (withoutValue > 0) {
    notes.push(
      `Palvelutulosta puuttuu ${visitWord(withoutValue)}, ${fromWhich(withoutValue)} puuttuu hinta tai kesto, joten erotusta ei lasketa.`,
    );
  }
  const plannedWithoutDuration = figures.plannedVisitsWithoutDuration;
  if (plannedWithoutDuration > 0) {
    notes.push(
      `Työaika-arviosta puuttuu ${visitWord(plannedWithoutDuration)}, ${fromWhich(plannedWithoutDuration)} ei ole suunniteltua kestoa.`,
    );
  }
  const partialWeek = figures.partialWeekPlannedVisitCount;
  if (partialWeek === 1) {
    notes.push('Lisäksi 1 käynti on suunniteltu viikolle, joka jatkuu jakson ulkopuolelle; sitä ei lasketa mukaan.');
  } else if (partialWeek > 1) {
    notes.push(
      `Lisäksi ${visitWord(partialWeek)} on suunniteltu viikoille, jotka jatkuvat jakson ulkopuolelle; niitä ei lasketa mukaan.`,
    );
  }
  if (figures.expenses.kind === 'unknown') {
    notes.push('Kaikkien käyntien kuluja ei tiedetä, joten kuluja ja erotusta ei näytetä.');
  }
  return notes;
}

/**
 * True when the period has no visits in any state. Never true while the cancelled visits are not
 * known, because the period could hold cancelled visits only.
 */
export function isEmptyReport(figures: ReportFigures): boolean {
  if (figures.cancelledVisitCount === null) {
    return false;
  }
  return (
    figures.completedVisitCount === 0 &&
    figures.plannedVisitCount === 0 &&
    figures.partialWeekPlannedVisitCount === 0 &&
    figures.cancelledVisitCount === 0
  );
}
