import { calculateResultCents, formatDuration, formatEuros } from '../visitRules';

interface VisitSummaryProps {
  /** The duration in minutes, or null while the times do not make a valid period. */
  minutes: number | null;
  /** The hourly price of the visit, typed or as a backend decimal, or null when there is none. */
  price: string | null;
}

/** A dash, with words for screen readers, while a value cannot be counted. */
function UnknownValue() {
  return (
    <strong>
      –<span className="sr-only">ei vielä tiedossa</span>
    </strong>
  );
}

/**
 * Kesto and Tulos on one line. Tulos is the hourly price times the hours, rounded as the
 * backend report counts it; it is shown only, never sent.
 */
export function VisitSummary({ minutes, price }: VisitSummaryProps) {
  let duration = <UnknownValue />;
  if (minutes !== null) {
    duration = <strong>{formatDuration(minutes)}</strong>;
  }

  let result = <UnknownValue />;
  const resultCents = calculateResultCents(price, minutes);
  if (resultCents !== null) {
    result = <strong>{formatEuros(resultCents)}</strong>;
  }

  return (
    <p className="visit-duration visit-summary">
      <span className="visit-summary__item">
        <span>Kesto</span> {duration}
      </span>
      <span className="visit-summary__item">
        <span>Tulos</span> {result}
      </span>
    </p>
  );
}
