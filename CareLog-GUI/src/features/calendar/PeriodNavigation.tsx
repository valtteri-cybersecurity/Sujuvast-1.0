import { useState } from 'react';
import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Plus } from 'lucide-react';
import { Button } from '../../components/Button';
import { isCalendarDate } from '../visits/visitTime';
import { MONTH_NAMES } from './calendarDates';
import type { CalendarView } from './calendarState';

interface PeriodNavigationProps {
  view: CalendarView;
  /** For example vko 50 (7.–13.12.2026), Joulukuu 2026 or Vuosi 2026. */
  title: string;
  /** A day of the shown period, the value of the picker. */
  anchor: string;
  isCurrent: boolean;
  years: number[];
  onPrevious: () => void;
  onNext: () => void;
  onCurrent: () => void;
  onPick: (day: string) => void;
  /** Lisää käynti; left out where nothing is added, for example in the reports. */
  onAdd?: () => void;
}

/** Edellinen, the shown period with a picker, Seuraava, a return to the current period and Lisää käynti. */
export function PeriodNavigation({
  view,
  title,
  anchor,
  isCurrent,
  years,
  onPrevious,
  onNext,
  onCurrent,
  onPick,
  onAdd,
}: PeriodNavigationProps) {
  const [isPickerOpen, setIsPickerOpen] = useState(false);
  let unit = 'viikko';
  let currentLabel = 'Tämä viikko';
  if (view === 'month') {
    unit = 'kuukausi';
    currentLabel = 'Tämä kuukausi';
  } else if (view === 'year') {
    unit = 'vuosi';
    currentLabel = 'Tämä vuosi';
  }
  let PickerIcon = ChevronDown;
  if (isPickerOpen) {
    PickerIcon = ChevronUp;
  }

  function pick(day: string) {
    if (isCalendarDate(day)) {
      setIsPickerOpen(false);
      onPick(day);
    }
  }

  let picker = null;
  if (view === 'week') {
    picker = (
      <div className="calendar-field">
        <label className="calendar-field__label" htmlFor="calendar-pick-day">
          Siirry viikkoon, jossa on päivä
        </label>
        <input
          id="calendar-pick-day"
          className="visit-control"
          type="date"
          value={anchor}
          onChange={(event) => pick(event.target.value)}
        />
      </div>
    );
  } else if (view === 'year') {
    picker = (
      <div className="calendar-field">
        <label className="calendar-field__label" htmlFor="calendar-pick-year">
          Vuosi
        </label>
        <select
          id="calendar-pick-year"
          className="visit-control"
          value={anchor.slice(0, 4)}
          onChange={(event) => pick(`${event.target.value}-01-01`)}
        >
          {years.map((year) => (
            <option key={year} value={String(year)}>
              {year}
            </option>
          ))}
        </select>
      </div>
    );
  } else {
    picker = (
      <div className="calendar-filters__details">
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-pick-month">
            Kuukausi
          </label>
          <select
            id="calendar-pick-month"
            className="visit-control"
            value={anchor.slice(5, 7)}
            onChange={(event) => pick(`${anchor.slice(0, 4)}-${event.target.value}-01`)}
          >
            {MONTH_NAMES.map((name, index) => (
              <option key={name} value={String(index + 1).padStart(2, '0')}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-pick-year">
            Vuosi
          </label>
          <select
            id="calendar-pick-year"
            className="visit-control"
            value={anchor.slice(0, 4)}
            onChange={(event) => pick(`${event.target.value}-${anchor.slice(5, 7)}-01`)}
          >
            {years.map((year) => (
              <option key={year} value={String(year)}>
                {year}
              </option>
            ))}
          </select>
        </div>
      </div>
    );
  }

  let currentButton = null;
  if (!isCurrent) {
    currentButton = (
      <button type="button" className="calendar-nav__button calendar-nav__button--current" onClick={onCurrent}>
        {currentLabel}
      </button>
    );
  }

  let addButton = null;
  if (onAdd) {
    addButton = (
      <Button variant="brand" icon={Plus} className="calendar-nav__add" onClick={onAdd}>
        Lisää käynti
      </Button>
    );
  }

  return (
    <div className="calendar-nav">
      <button type="button" className="calendar-nav__button" onClick={onPrevious}>
        <ChevronLeft aria-hidden="true" />
        <span>{`Edellinen ${unit}`}</span>
      </button>
      <div className="calendar-nav__period">
        <button
          type="button"
          className="calendar-nav__title"
          aria-expanded={isPickerOpen}
          aria-controls="calendar-period-picker"
          onClick={() => setIsPickerOpen(!isPickerOpen)}
        >
          <CalendarDays aria-hidden="true" />
          <span aria-live="polite">{title}</span>
          <PickerIcon aria-hidden="true" />
        </button>
        <div id="calendar-period-picker" className="calendar-nav__picker" hidden={!isPickerOpen}>
          {picker}
        </div>
      </div>
      <button type="button" className="calendar-nav__button" onClick={onNext}>
        <span>{`Seuraava ${unit}`}</span>
        <ChevronRight aria-hidden="true" />
      </button>
      {currentButton}
      {addButton}
    </div>
  );
}
