import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { WEEKDAY_SHORT, firstOfMonth, formatDayMonth, isoWeekOf, lastOfMonth, monthGridWeeks, monthOf } from './calendarDates';
import { visitTimeText, visitsOnDay, weekOnlyVisitsInRange } from './calendarRules';
import { clientLabel } from './visitDisplay';
import type { VisitActions } from './visitDisplay';
import { WeekOnlyStrip } from './WeekView';

/** A wide screen lists this many visits in a day; the rest are behind +N, a click away. */
const VISIBLE_ITEMS = 3;

interface MonthViewProps {
  month: string;
  today: string;
  visits: VisitRecord[];
  options: CalendarOptions;
  actions: VisitActions;
  isCompact: boolean;
  onOpenDay: (day: string) => void;
}

function countText(count: number): string {
  if (count === 1) {
    return '1 käynti';
  }
  return `${count} käyntiä`;
}

/**
 * A grid of seven columns, Monday first, with the ISO week numbers. Every day shows its count
 * and a few visits; a click on a day opens all of its visits, so none is ever out of reach.
 */
export function MonthView({ month, today, visits, options, actions, isCompact, onOpenDay }: MonthViewProps) {
  const weeks = monthGridWeeks(month);
  const weekOnly = weekOnlyVisitsInRange(visits, firstOfMonth(month), lastOfMonth(month));

  return (
    <div className="calendar-month">
      <WeekOnlyStrip visits={weekOnly} options={options} actions={actions} title="Viikolle suunnitellut" />
      <table className="calendar-month__grid">
        <caption className="sr-only">Kuukauden käynnit päivittäin</caption>
        <thead>
          <tr>
            <th scope="col" className="calendar-month__week-head">
              <abbr title="Viikko">Vko</abbr>
            </th>
            {WEEKDAY_SHORT.map((name) => (
              <th key={name} scope="col">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {weeks.map((week) => (
            <tr key={week[0]}>
              <th scope="row" className="calendar-month__week">
                {isoWeekOf(week[0]).week}
              </th>
              {week.map((day) => {
                const dayVisits = visitsOnDay(visits, day);
                const classes = ['calendar-month__day'];
                if (monthOf(day) !== month) {
                  classes.push('calendar-month__day--outside');
                }
                if (day === today) {
                  classes.push('calendar-month__day--today');
                }
                let current: 'date' | undefined;
                if (day === today) {
                  current = 'date';
                }
                let items = null;
                if (!isCompact && dayVisits.length > 0) {
                  const shown = dayVisits.slice(0, VISIBLE_ITEMS);
                  let more = null;
                  if (dayVisits.length > VISIBLE_ITEMS) {
                    more = <span className="calendar-month__more">{`+${dayVisits.length - VISIBLE_ITEMS}`}</span>;
                  }
                  items = (
                    <span className="calendar-month__items" aria-hidden="true">
                      {shown.map((visit) => (
                        <span key={visit.id} className={`calendar-month__item calendar-month__item--${visit.status}`}>
                          <span className="calendar-month__time">{visitTimeText(visit).slice(0, 5)}</span>
                          <span className="calendar-month__client">{clientLabel(visit, options)}</span>
                        </span>
                      ))}
                      {more}
                    </span>
                  );
                }
                let count = null;
                if (dayVisits.length > 0) {
                  count = <span className="calendar-month__count">{dayVisits.length}</span>;
                }
                return (
                  <td key={day} className={classes.join(' ')}>
                    <button
                      type="button"
                      className="calendar-month__day-button"
                      aria-current={current}
                      aria-label={`${formatDayMonth(day)}${day.slice(0, 4)}, ${countText(dayVisits.length)}`}
                      onClick={() => onOpenDay(day)}
                    >
                      <span className="calendar-month__number">{Number(day.slice(8, 10))}</span>
                      {count}
                      {items}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
