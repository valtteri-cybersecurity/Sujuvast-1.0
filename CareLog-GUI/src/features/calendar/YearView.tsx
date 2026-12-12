import { CalendarDays, CarFront, Clock3, Coins, Users } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { VisitRecord } from '../../types/visitRecord';
import { formatFinnishCurrency } from '../home/financialResult';
import { MONTH_NAMES } from './calendarDates';
import { formatDistance, formatMinutes, yearMonthTotals } from './calendarRules';

interface FigureProps {
  icon: LucideIcon;
  label: string;
  value: string;
  detail?: string;
}

function Figure({ icon: Icon, label, value, detail = '' }: FigureProps) {
  let detailText = null;
  if (detail) {
    detailText = <span className="calendar-year__detail">{detail}</span>;
  }
  return (
    <div className="calendar-year__figure">
      <dt>
        <Icon aria-hidden="true" />
        {`${label}:`}
      </dt>
      <dd>
        {value}
        {detailText}
      </dd>
    </div>
  );
}

interface YearViewProps {
  year: number;
  today: string;
  visits: VisitRecord[];
  /** Opens a month, for example 2026-12, in the month view. */
  onOpenMonth: (month: string) => void;
}

/**
 * The twelve months of a year with the figures of their completed visits. A click on a month
 * opens it in the month view. The figures follow the same rules as the period summaries.
 */
export function YearView({ year, today, visits, onOpenMonth }: YearViewProps) {
  const months = yearMonthTotals(visits, year);
  return (
    <ol className="calendar-year" aria-label={`Vuoden ${year} kuukaudet`}>
      {months.map((entry, index) => {
        const name = MONTH_NAMES[index];
        const totals = entry.totals;
        const classes = ['calendar-year__month'];
        let current: 'date' | undefined;
        if (entry.month === today.slice(0, 7)) {
          classes.push('calendar-year__month--current');
          current = 'date';
        }
        let planned = '';
        if (totals.plannedCount > 0) {
          planned = `suunniteltu ${totals.plannedCount}`;
        }
        return (
          <li key={entry.month} className={classes.join(' ')}>
            <h2 className="calendar-year__name">
              <button
                type="button"
                className="calendar-year__open"
                aria-current={current}
                onClick={() => onOpenMonth(entry.month)}
              >
                <CalendarDays aria-hidden="true" />
                <span>{name}</span>
                <span className="sr-only">{` ${year}`}</span>
              </button>
            </h2>
            <dl className="calendar-year__figures">
              <Figure icon={Users} label="Käynnit" value={String(totals.completedCount)} detail={planned} />
              <Figure icon={Clock3} label="Työaika" value={formatMinutes(totals.completedMinutes)} />
              <Figure icon={CarFront} label="Kilometrit" value={formatDistance(totals.completedDistance)} />
              <Figure icon={Coins} label="Tulos" value={formatFinnishCurrency(totals.resultCents)} />
            </dl>
          </li>
        );
      })}
    </ol>
  );
}
