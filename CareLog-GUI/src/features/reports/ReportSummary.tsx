import { CarFront, Clock3, Coins, ReceiptText, Scale, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { formatDistance, formatMinutes } from '../calendar/calendarRules';
import { formatEuros } from '../visits/visitRules';
import {
  formatChange,
  formatMeasure,
  knownExpenses,
  measureValue,
  missingFromMeasure,
  valueMinusExpenses,
} from './reportFormat';
import type { ReportMeasure } from './reportFormat';
import type { ReportFigures } from './reportGateway';

interface Comparison {
  measure: ReportMeasure;
  previous: number;
  current: number;
}

interface FigureTileProps {
  icon: LucideIcon;
  label: string;
  value: string;
  details?: string[];
  comparison?: Comparison | null;
  /** The name of the compared period, for example Edellinen kuukausi. */
  previousLabel: string;
  highlight?: boolean;
  /** The value is not known, so a shorter text style keeps it on one line. */
  missing?: boolean;
}

function FigureTile({
  icon: Icon,
  label,
  value,
  details = [],
  comparison = null,
  previousLabel,
  highlight = false,
  missing = false,
}: FigureTileProps) {
  const classes = ['calendar-summary__tile', 'reports-tile'];
  if (highlight) {
    classes.push('calendar-summary__tile--gold');
  }
  const valueClasses = ['calendar-summary__value'];
  if (missing) {
    valueClasses.push('calendar-summary__value--missing');
  }
  let compared = null;
  if (comparison) {
    const previousText = formatMeasure(comparison.measure, comparison.previous);
    const change = formatChange(comparison.measure, comparison.current - comparison.previous);
    compared = <span className="reports-tile__compare">{`${previousLabel}: ${previousText} (${change})`}</span>;
  }
  // A term and its description are direct children of the group, as a description list needs.
  return (
    <div className={classes.join(' ')}>
      <dt className="reports-tile__term">
        <Icon className="reports-tile__icon" aria-hidden="true" />
        <span className="calendar-summary__label">{label}</span>
      </dt>
      <dd className="reports-tile__content">
        <span className={valueClasses.join(' ')}>{value}</span>
        {details.map((detail) => (
          <span key={detail} className="calendar-summary__detail">
            {detail}
          </span>
        ))}
        {compared}
      </dd>
    </div>
  );
}

function compare(measure: ReportMeasure, current: number | null, previous: number | null): Comparison | null {
  if (current === null || previous === null) {
    return null;
  }
  return { measure, current, previous };
}

/** The details of a figure, with a mark when visits are missing from it. */
function partialDetails(figures: ReportFigures, measure: ReportMeasure, details: string[]): string[] {
  if (missingFromMeasure(figures, measure) > 0) {
    return ['osittainen luku', ...details];
  }
  return details;
}

/** The comparison of a measure, left out when either period lacks visits from it. */
function compareMeasure(measure: ReportMeasure, figures: ReportFigures, previous: ReportFigures): Comparison | null {
  if (missingFromMeasure(figures, measure) > 0 || missingFromMeasure(previous, measure) > 0) {
    return null;
  }
  return compare(measure, measureValue(figures, measure), measureValue(previous, measure));
}

interface ReportSummaryProps {
  figures: ReportFigures;
  previous: ReportFigures;
  previousLabel: string;
}

/**
 * The figures of the period beside those of the period before. A figure that the data cannot
 * give is named missing, never shown as zero, and has no comparison.
 */
export function ReportSummary({ figures, previous, previousLabel }: ReportSummaryProps) {
  const visitDetails: string[] = [];
  let planned = `suunniteltu ${figures.plannedVisitCount}`;
  if (figures.cancelledVisitCount !== null) {
    planned = `${planned} · peruttu ${figures.cancelledVisitCount}`;
  }
  visitDetails.push(planned);

  const timeDetails: string[] = [];
  if (figures.plannedMinutes > 0) {
    timeDetails.push(`suunniteltujen arvio ${formatMinutes(figures.plannedMinutes)}`);
  }

  const distanceDetails: string[] = [];
  if (figures.distanceSources) {
    const sources = figures.distanceSources;
    distanceDetails.push(
      `GPS ${formatDistance(sources.gpsHundredths)} · käsin ${formatDistance(sources.manualHundredths)} · reittipohja ${formatDistance(sources.templateHundredths)}`,
    );
  }

  let expensesValue = 'Ei tiedossa';
  let expensesDetails: string[] = [];
  const expenses = knownExpenses(figures);
  if (expenses !== null) {
    expensesValue = formatEuros(expenses);
  } else if (figures.expenses.kind === 'not-by-filter') {
    expensesValue = 'Ei eritelty';
    expensesDetails = ['kuluja ei kohdisteta asiakkaalle tai palvelulle'];
  }

  const difference = valueMinusExpenses(figures);
  let differenceValue = 'Ei laskettavissa';
  if (difference !== null) {
    differenceValue = formatEuros(difference);
  }

  return (
    <section className="reports-summary" aria-labelledby="reports-summary-title">
      <h2 id="reports-summary-title" className="reports-section__title">
        Yhteenveto
      </h2>
      <dl className="reports-figures">
        <FigureTile
          icon={Users}
          label="Toteutuneet käynnit"
          value={String(figures.completedVisitCount)}
          details={visitDetails}
          comparison={compareMeasure('visits', figures, previous)}
          previousLabel={previousLabel}
        />
        <FigureTile
          icon={Clock3}
          label="Toteutunut työaika"
          value={formatMinutes(figures.completedMinutes)}
          details={partialDetails(figures, 'minutes', timeDetails)}
          comparison={compareMeasure('minutes', figures, previous)}
          previousLabel={previousLabel}
        />
        <FigureTile
          icon={CarFront}
          label="Kilometrit"
          value={formatDistance(figures.distanceHundredths)}
          details={partialDetails(figures, 'distance', distanceDetails)}
          comparison={compareMeasure('distance', figures, previous)}
          previousLabel={previousLabel}
        />
        <FigureTile
          icon={Coins}
          label="Laskennallinen palvelutulo"
          value={formatEuros(figures.serviceValueCents)}
          details={partialDetails(figures, 'value', ['laskettu hinnoista, ei maksettu tulo'])}
          comparison={compareMeasure('value', figures, previous)}
          previousLabel={previousLabel}
        />
        <FigureTile
          icon={ReceiptText}
          label="Kulut"
          value={expensesValue}
          details={expensesDetails}
          comparison={compare('value', expenses, knownExpenses(previous))}
          previousLabel={previousLabel}
          missing={expenses === null}
        />
        <FigureTile
          icon={Scale}
          label="Palvelutulo − kulut"
          value={differenceValue}
          details={['ei kirjanpidon tulos']}
          comparison={compare('value', difference, valueMinusExpenses(previous))}
          previousLabel={previousLabel}
          highlight
          missing={difference === null}
        />
      </dl>
    </section>
  );
}
