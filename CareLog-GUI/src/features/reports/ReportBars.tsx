import { MONTH_NAMES } from '../calendar/calendarDates';
import { formatMeasure, measureValue, missingFromMeasure } from './reportFormat';
import type { ReportMeasure } from './reportFormat';
import type { ReportFigures } from './reportGateway';

const MEASURE_LABELS: Record<ReportMeasure, string> = {
  visits: 'Käynnit',
  minutes: 'Työaika',
  distance: 'Kilometrit',
  value: 'Laskennallinen palvelutulo',
};

const MEASURES: ReportMeasure[] = ['visits', 'minutes', 'distance', 'value'];

/** The value beside a bar, marked when visits are missing from it. */
function BarValue({ figures, measure }: { figures: ReportFigures; measure: ReportMeasure }) {
  let partial = null;
  if (missingFromMeasure(figures, measure) > 0) {
    partial = (
      <>
        {' '}
        <span className="reports-bars__partial">osittainen</span>
      </>
    );
  }
  return (
    <span className="reports-bars__value">
      {formatMeasure(measure, measureValue(figures, measure))}
      {partial}
    </span>
  );
}

/** A bar as an SVG shape, so no inline style is needed. The value is read from the text beside it. */
function Bar({ value, largest, previous = false }: { value: number; largest: number; previous?: boolean }) {
  let width = 0;
  if (largest > 0 && value > 0) {
    width = Math.max(1, Math.round((value / largest) * 100));
  }
  let className = 'reports-bars__bar';
  if (previous) {
    className = 'reports-bars__bar reports-bars__bar--previous';
  }
  return (
    <svg className="reports-bars__track" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false">
      <rect className={className} x="0" y="0" width={width} height="10" rx="2" />
    </svg>
  );
}

interface MeasureChoiceProps {
  measure: ReportMeasure;
  onSelect: (measure: ReportMeasure) => void;
}

function MeasureChoice({ measure, onSelect }: MeasureChoiceProps) {
  return (
    <div className="calendar-toggle reports-measures" role="group" aria-label="Kuvaajan luku">
      {MEASURES.map((item) => (
        <button
          key={item}
          type="button"
          className="calendar-toggle__button"
          aria-pressed={item === measure}
          onClick={() => onSelect(item)}
        >
          {MEASURE_LABELS[item]}
        </button>
      ))}
    </div>
  );
}

interface MonthBarsProps {
  year: string;
  months: ReportFigures[];
  measure: ReportMeasure;
  onSelectMeasure: (measure: ReportMeasure) => void;
}

/** The chosen figure of each month of the year as a bar with its value. */
export function MonthBars({ year, months, measure, onSelectMeasure }: MonthBarsProps) {
  let largest = 0;
  for (const figures of months) {
    largest = Math.max(largest, measureValue(figures, measure));
  }
  return (
    <section className="reports-chart" aria-labelledby="reports-chart-title">
      <div className="reports-chart__header">
        <h2 id="reports-chart-title" className="reports-section__title">
          Kuukausittain
        </h2>
        <MeasureChoice measure={measure} onSelect={onSelectMeasure} />
      </div>
      <ol className="reports-bars" aria-label={`${MEASURE_LABELS[measure]} kuukausittain ${year}`}>
        {months.map((figures, index) => {
          const value = measureValue(figures, measure);
          return (
            <li key={MONTH_NAMES[index]} className="reports-bars__row">
              <span className="reports-bars__label">{MONTH_NAMES[index]}</span>
              <Bar value={value} largest={largest} />
              <BarValue figures={figures} measure={measure} />
            </li>
          );
        })}
      </ol>
    </section>
  );
}

interface ComparisonBarsProps {
  current: ReportFigures;
  previous: ReportFigures;
  currentLabel: string;
  previousLabel: string;
}

/** Each main figure of the period beside the same figure of the period before. */
export function ComparisonBars({ current, previous, currentLabel, previousLabel }: ComparisonBarsProps) {
  return (
    <section className="reports-chart" aria-labelledby="reports-chart-title">
      <div className="reports-chart__header">
        <h2 id="reports-chart-title" className="reports-section__title">
          Vertailu
        </h2>
        <p className="reports-chart__legend" aria-hidden="true">
          <span className="reports-chart__key" />
          {currentLabel}
          <span className="reports-chart__key reports-chart__key--previous" />
          {previousLabel}
        </p>
      </div>
      <div className="reports-compare">
        {MEASURES.map((measure) => {
          const now = measureValue(current, measure);
          const before = measureValue(previous, measure);
          const largest = Math.max(now, before);
          return (
            <div key={measure} className="reports-compare__group" role="group" aria-label={MEASURE_LABELS[measure]}>
              <h3 className="reports-compare__title">{MEASURE_LABELS[measure]}</h3>
              <div className="reports-bars__row">
                <span className="reports-bars__label">{currentLabel}</span>
                <Bar value={now} largest={largest} />
                <BarValue figures={current} measure={measure} />
              </div>
              <div className="reports-bars__row">
                <span className="reports-bars__label">{previousLabel}</span>
                <Bar value={before} largest={largest} previous />
                <BarValue figures={previous} measure={measure} />
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
