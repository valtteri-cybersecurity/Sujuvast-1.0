import { useState } from 'react';
import { CalendarDays, ChevronDown, ChevronUp, RotateCcw, Settings } from 'lucide-react';
import type { CalendarOptions, VisitStatus } from '../../types/visitRecord';
import { MONTH_NAMES } from './calendarDates';
import { STATUS_LABELS, countCriteria, createEmptyCriteria } from './calendarRules';
import type { DatePreset, SearchCriteria } from './calendarRules';
import { NameCombobox } from './NameCombobox';

const PRESET_CHOICES: { value: DatePreset; label: string }[] = [
  { value: 'all', label: 'Kaikki käynnit' },
  { value: 'past', label: 'Menneet' },
  { value: 'upcoming', label: 'Tulevat' },
  { value: 'today', label: 'Tänään' },
  { value: 'this-week', label: 'Tämä viikko' },
  { value: 'this-month', label: 'Tämä kuukausi' },
  { value: 'month-year', label: 'Kuukausi ja vuosi' },
  { value: 'range', label: 'Aikaväli' },
];

const STATUS_CHOICES: VisitStatus[] = ['planned', 'completed', 'cancelled'];

interface SearchFiltersProps {
  criteria: SearchCriteria;
  options: CalendarOptions;
  /** The browsed week or month as a range, shown while no date criterion is chosen. */
  periodText: string;
  /** The years offered for month-year, the newest first. */
  years: number[];
  today: string;
  /** Gets only the changed criteria; the page adds them to the criteria written last. */
  onChange: (changes: Partial<SearchCriteria>) => void;
}

/**
 * Päivämäärä, Asiakas and Palvelu side by side, with the state under Lisävalinnat. The criteria
 * are combined: a visit must match every one of them.
 */
export function SearchFilters({ criteria, options, periodText, years, today, onChange }: SearchFiltersProps) {
  const [isMoreOpen, setIsMoreOpen] = useState(criteria.status !== null);
  const count = countCriteria(criteria);

  function change(changes: Partial<SearchCriteria>) {
    onChange(changes);
  }

  function choosePreset(value: string) {
    let preset: DatePreset | null = null;
    for (const choice of PRESET_CHOICES) {
      if (choice.value === value) {
        preset = choice.value;
      }
    }
    const changes: Partial<SearchCriteria> = { datePreset: preset, year: null, month: null, from: '', to: '' };
    if (preset === 'month-year') {
      changes.year = Number(today.slice(0, 4));
      changes.month = Number(today.slice(5, 7));
    }
    change(changes);
  }

  function chooseStatus(value: string) {
    let status: VisitStatus | null = null;
    for (const choice of STATUS_CHOICES) {
      if (choice === value) {
        status = choice;
      }
    }
    change({ status });
  }

  let dateDetails = null;
  if (criteria.datePreset === 'month-year') {
    let monthValue = '';
    if (criteria.month !== null) {
      monthValue = String(criteria.month);
    }
    let yearValue = today.slice(0, 4);
    if (criteria.year !== null) {
      yearValue = String(criteria.year);
    }
    dateDetails = (
      <div className="calendar-filters__details">
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-month">
            Kuukausi
          </label>
          <select
            id="calendar-month"
            className="visit-control"
            value={monthValue}
            onChange={(event) => {
              let month: number | null = null;
              if (event.target.value) {
                month = Number(event.target.value);
              }
              change({ month });
            }}
          >
            <option value="">Koko vuosi</option>
            {MONTH_NAMES.map((name, index) => (
              <option key={name} value={String(index + 1)}>
                {name}
              </option>
            ))}
          </select>
        </div>
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-year">
            Vuosi
          </label>
          <select
            id="calendar-year"
            className="visit-control"
            value={yearValue}
            onChange={(event) => change({ year: Number(event.target.value) })}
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
  } else if (criteria.datePreset === 'range') {
    dateDetails = (
      <div className="calendar-filters__details">
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-from">
            Alkaen
          </label>
          <input
            id="calendar-from"
            className="visit-control"
            type="date"
            value={criteria.from}
            max={criteria.to || undefined}
            onChange={(event) => change({ from: event.target.value })}
          />
        </div>
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-to">
            Päättyen
          </label>
          <input
            id="calendar-to"
            className="visit-control"
            type="date"
            value={criteria.to}
            min={criteria.from || undefined}
            onChange={(event) => change({ to: event.target.value })}
          />
        </div>
      </div>
    );
  }

  let MoreIcon = ChevronDown;
  if (isMoreOpen) {
    MoreIcon = ChevronUp;
  }
  let moreStatus = null;
  if (criteria.status !== null) {
    moreStatus = <span className="calendar-filters__badge">1</span>;
  }

  let clearButton = null;
  if (count > 0) {
    clearButton = (
      <button type="button" className="calendar-text-button" onClick={() => onChange(createEmptyCriteria())}>
        <RotateCcw aria-hidden="true" />
        <span>Tyhjennä hakuehdot</span>
      </button>
    );
  }

  let presetValue = '';
  if (criteria.datePreset !== null) {
    presetValue = criteria.datePreset;
  }
  let statusValue = '';
  if (criteria.status !== null) {
    statusValue = criteria.status;
  }

  return (
    <div className="calendar-filters">
      <div className="calendar-filters__row">
        <div className="calendar-field calendar-field--date">
          <label className="calendar-field__label" htmlFor="calendar-date">
            Päivämäärä
          </label>
          <div className="calendar-select">
            <CalendarDays className="calendar-select__icon" aria-hidden="true" />
            <select
              id="calendar-date"
              className="visit-control calendar-select__control"
              value={presetValue}
              onChange={(event) => choosePreset(event.target.value)}
            >
              <option value="">{periodText}</option>
              {PRESET_CHOICES.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
            </select>
          </div>
        </div>
        <NameCombobox
          id="calendar-client"
          label="Asiakas"
          placeholder="Hae asiakasta…"
          allLabel="Kaikki asiakkaat"
          names={options.clients}
          selectedId={criteria.clientId}
          onSelect={(clientId) => change({ clientId })}
        />
        <NameCombobox
          id="calendar-service"
          label="Palvelu"
          placeholder="Hae palvelua…"
          allLabel="Kaikki palvelut"
          names={options.services}
          selectedId={criteria.serviceId}
          onSelect={(serviceId) => change({ serviceId })}
        />
      </div>
      {dateDetails}
      <div className="calendar-filters__more">
        <button
          type="button"
          className="calendar-text-button"
          aria-expanded={isMoreOpen}
          aria-controls="calendar-more-panel"
          onClick={() => setIsMoreOpen(!isMoreOpen)}
        >
          <Settings aria-hidden="true" />
          <span>Lisävalinnat</span>
          {moreStatus}
          <MoreIcon aria-hidden="true" />
        </button>
        {clearButton}
      </div>
      <div id="calendar-more-panel" className="calendar-filters__details" hidden={!isMoreOpen}>
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="calendar-status">
            Tila
          </label>
          <select
            id="calendar-status"
            className="visit-control"
            value={statusValue}
            onChange={(event) => chooseStatus(event.target.value)}
          >
            <option value="">Kaikki</option>
            {STATUS_CHOICES.map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  );
}
