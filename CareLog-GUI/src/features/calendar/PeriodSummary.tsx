import { CalendarDays, CarFront, Clock3, Coins, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { formatFinnishCurrency } from '../home/financialResult';
import { formatDistance, formatMinutes } from './calendarRules';
import type { VisitTotals } from './calendarRules';

interface SummaryTileProps {
  icon: LucideIcon;
  label: string;
  value: string;
  /** A second line, for example the planned estimate. */
  detail?: string;
  highlight?: boolean;
  /** The value is unknown, so a shorter text style keeps the words on one line. */
  missing?: boolean;
}

function SummaryTile({ icon: Icon, label, value, detail = '', highlight = false, missing = false }: SummaryTileProps) {
  const classes = ['calendar-summary__tile'];
  if (highlight) {
    classes.push('calendar-summary__tile--gold');
  }
  const valueClasses = ['calendar-summary__value'];
  if (missing) {
    valueClasses.push('calendar-summary__value--missing');
  }
  let detailLine = null;
  if (detail) {
    detailLine = <span className="calendar-summary__detail">{detail}</span>;
  }
  return (
    <div className={classes.join(' ')}>
      <Icon className="calendar-summary__icon" aria-hidden="true" />
      <div className="calendar-summary__text">
        <span className="calendar-summary__label">{label}</span>
        <span className={valueClasses.join(' ')}>{value}</span>
        {detailLine}
      </div>
    </div>
  );
}

interface PeriodSummaryProps {
  /** Viikon yhteenveto or Kuukauden yhteenveto. */
  title: string;
  totals: VisitTotals;
}

/**
 * The completed visits of the shown period: count, work time, kilometres and result. The planned
 * visits are shown apart as an estimate; a cancelled visit is never counted.
 */
export function PeriodSummary({ title, totals }: PeriodSummaryProps) {
  let plannedCount = '';
  if (totals.plannedCount > 0) {
    plannedCount = `suunniteltu ${totals.plannedCount}`;
  }
  let plannedTime = '';
  if (totals.plannedMinutes > 0) {
    plannedTime = `arvio +${formatMinutes(totals.plannedMinutes)}`;
  }
  return (
    <section className="calendar-summary" aria-label={title}>
      <div className="calendar-summary__heading">
        <CalendarDays className="calendar-summary__heading-icon" aria-hidden="true" />
        <h2 className="calendar-summary__title">{title}</h2>
      </div>
      <SummaryTile icon={Users} label="Käynnit" value={String(totals.completedCount)} detail={plannedCount} />
      <SummaryTile icon={Clock3} label="Työaika" value={formatMinutes(totals.completedMinutes)} detail={plannedTime} />
      <SummaryTile icon={CarFront} label="Kilometrit" value={formatDistance(totals.completedDistance)} />
      <SummaryTile
        icon={Coins}
        label="Tulos"
        value={formatFinnishCurrency(totals.resultCents)}
        highlight
        missing={totals.resultCents === null}
      />
    </section>
  );
}
