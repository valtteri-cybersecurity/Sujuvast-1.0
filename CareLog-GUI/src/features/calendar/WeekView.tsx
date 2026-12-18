import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { WEEKDAY_LONG, WEEKDAY_SHORT, formatDayMonth, weekDays } from './calendarDates';
import { visitsOnDay, weekOnlyVisits } from './calendarRules';
import { VisitCard } from './VisitCard';
import type { VisitActions } from './visitDisplay';

const EMPTY_DAY_TEXT = 'Ei sovittuja käyntejä.';

interface WeekViewProps {
  monday: string;
  today: string;
  visits: VisitRecord[];
  options: CalendarOptions;
  actions: VisitActions;
  /** The chosen day; a phone shows its visits, a wide screen marks it for Lisää käynti. */
  selectedDay: string | null;
  isCompact: boolean;
  onSelectDay: (day: string) => void;
}

function countText(count: number): string {
  if (count === 1) {
    return '1 käynti';
  }
  return `${count} käyntiä`;
}

interface WeekOnlyStripProps {
  visits: VisitRecord[];
  options: CalendarOptions;
  actions: VisitActions;
  title: string;
}

/** The visits planned for a week without a day. They are never placed on an invented day. */
export function WeekOnlyStrip({ visits, options, actions, title }: WeekOnlyStripProps) {
  if (visits.length === 0) {
    return null;
  }
  return (
    <section className="calendar-week-only" aria-label={title}>
      <h2 className="calendar-week-only__title">{title}</h2>
      <div className="calendar-week-only__list">
        {visits.map((visit) => (
          <VisitCard key={visit.id} visit={visit} options={options} actions={actions} showDay />
        ))}
      </div>
    </section>
  );
}

/**
 * Monday to Sunday side by side on a wide screen. A phone shows a strip of the seven days with
 * their counts, and the visits of the chosen day below it as large cards.
 */
export function WeekView({ monday, today, visits, options, actions, selectedDay, isCompact, onSelectDay }: WeekViewProps) {
  const days = weekDays(monday);
  const weekOnly = (
    <WeekOnlyStrip
      visits={weekOnlyVisits(visits, monday)}
      options={options}
      actions={actions}
      title="Viikolle suunnitellut"
    />
  );

  if (isCompact) {
    let chosen = days[0];
    if (selectedDay && days.includes(selectedDay)) {
      chosen = selectedDay;
    } else if (days.includes(today)) {
      chosen = today;
    }
    const chosenVisits = visitsOnDay(visits, chosen);
    let dayContent = <p className="calendar-day__empty">{EMPTY_DAY_TEXT}</p>;
    if (chosenVisits.length > 0) {
      dayContent = (
        <div className="calendar-day__list">
          {chosenVisits.map((visit) => (
            <VisitCard key={visit.id} visit={visit} options={options} actions={actions} />
          ))}
        </div>
      );
    }
    return (
      <div className="calendar-week calendar-week--compact">
        <div className="calendar-strip" role="group" aria-label="Viikon päivät">
          {days.map((day, index) => {
            const count = visitsOnDay(visits, day).length;
            const classes = ['calendar-strip__day'];
            if (day === today) {
              classes.push('calendar-strip__day--today');
            }
            let dot = null;
            if (count > 0) {
              dot = <span className="calendar-strip__count">{count}</span>;
            }
            let current: 'date' | undefined;
            if (day === today) {
              current = 'date';
            }
            return (
              <button
                key={day}
                type="button"
                className={classes.join(' ')}
                aria-pressed={day === chosen}
                aria-current={current}
                aria-label={`${WEEKDAY_LONG[index]} ${formatDayMonth(day)}, ${countText(count)}`}
                onClick={() => onSelectDay(day)}
              >
                <span className="calendar-strip__weekday">{WEEKDAY_SHORT[index]}</span>
                <span className="calendar-strip__date">{formatDayMonth(day)}</span>
                {dot}
              </button>
            );
          })}
        </div>
        {weekOnly}
        <section className="calendar-day" aria-label={`${WEEKDAY_LONG[days.indexOf(chosen)]} ${formatDayMonth(chosen)}`}>
          <h2 className="calendar-day__title">
            {`${WEEKDAY_LONG[days.indexOf(chosen)]} ${formatDayMonth(chosen)}`}
            <span className="calendar-day__count">{countText(chosenVisits.length)}</span>
          </h2>
          {dayContent}
        </section>
      </div>
    );
  }

  return (
    <div className="calendar-week">
      {weekOnly}
      <div className="calendar-week__grid">
        {days.map((day, index) => {
          const dayVisits = visitsOnDay(visits, day);
          const classes = ['calendar-week__day'];
          if (day === today) {
            classes.push('calendar-week__day--today');
          }
          if (day === selectedDay) {
            classes.push('calendar-week__day--selected');
          }
          let current: 'date' | undefined;
          if (day === today) {
            current = 'date';
          }
          let content = <p className="calendar-day__empty">{EMPTY_DAY_TEXT}</p>;
          if (dayVisits.length > 0) {
            content = (
              <div className="calendar-day__list">
                {dayVisits.map((visit) => (
                  <VisitCard key={visit.id} visit={visit} options={options} actions={actions} />
                ))}
              </div>
            );
          }
          return (
            <section
              key={day}
              className={classes.join(' ')}
              aria-label={`${WEEKDAY_LONG[index]} ${formatDayMonth(day)}, ${countText(dayVisits.length)}`}
            >
              <h2 className="calendar-week__heading">
                <button
                  type="button"
                  className="calendar-week__day-button"
                  aria-pressed={day === selectedDay}
                  aria-current={current}
                  onClick={() => onSelectDay(day)}
                >
                  {`${WEEKDAY_SHORT[index]} ${formatDayMonth(day)}`}
                </button>
              </h2>
              {content}
            </section>
          );
        })}
      </div>
    </div>
  );
}
