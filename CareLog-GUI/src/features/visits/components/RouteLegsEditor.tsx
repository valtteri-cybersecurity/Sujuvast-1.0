import { useEffect, useRef } from 'react';
import { ArrowRight, Plus, Trash2 } from 'lucide-react';
import type { FieldErrors, RouteLegDraft } from '../../../types/visit';
import { legFieldId } from '../completionRules';
import { LOCATION_SUGGESTIONS, MAXIMUM_LOCATION_LENGTH, createRouteLeg } from '../visitRules';

// Marks the add button as the next focus target; every other target is a field id.
const ADD_BUTTON_TARGET = 'add-button';

interface RouteLegsEditorProps {
  /** Starts the ids of the fields, for example stop or trip-leg. */
  prefix: string;
  legs: RouteLegDraft[];
  errors: FieldErrors;
  /** Shows the optional kilometres of the driven trip. */
  withDistance: boolean;
  /** Names one row for screen readers, for example Pysähdys. */
  rowName: string;
  addLabel: string;
  onChange: (legs: RouteLegDraft[], editedFieldId: string) => void;
}

interface LegInputProps {
  id: string;
  label: string;
  value: string;
  error?: string;
  placeholder: string;
  className: string;
  list?: string;
  numeric?: boolean;
  onChange: (value: string) => void;
}

function LegInput({ id, label, value, error, placeholder, className, list, numeric = false, onChange }: LegInputProps) {
  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = `${id}-error`;
    errorMessage = (
      <p className="form-field__error" id={describedBy} role="alert">
        {error}
      </p>
    );
  }
  let inputMode: 'decimal' | undefined;
  let maxLength = MAXIMUM_LOCATION_LENGTH;
  if (numeric) {
    inputMode = 'decimal';
    maxLength = 12;
  }

  return (
    <div className={`visit-legs__cell ${className}`}>
      <label className="sr-only" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        className="visit-control visit-legs__input"
        type="text"
        inputMode={inputMode}
        autoComplete="off"
        list={list}
        maxLength={maxLength}
        placeholder={placeholder}
        value={value}
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
      />
      {errorMessage}
    </div>
  );
}

/** Rows of a route: where each leg starts and where it ends. */
export function RouteLegsEditor({ prefix, legs, errors, withDistance, rowName, addLabel, onChange }: RouteLegsEditorProps) {
  const addRef = useRef<HTMLButtonElement>(null);
  // A new or removed row changes the fields, so focus is moved after the render.
  const pendingFocus = useRef('');
  const placesId = `${prefix}-places`;

  useEffect(() => {
    if (pendingFocus.current === ADD_BUTTON_TARGET) {
      addRef.current?.focus();
    } else if (pendingFocus.current) {
      document.getElementById(pendingFocus.current)?.focus();
    }
    pendingFocus.current = '';
  });

  function changeLeg(key: number, part: 'from' | 'to' | 'distance', value: string) {
    const changed: RouteLegDraft[] = [];
    for (const leg of legs) {
      if (leg.key === key) {
        changed.push({ ...leg, [part]: value });
      } else {
        changed.push(leg);
      }
    }
    onChange(changed, legFieldId(prefix, key, part));
  }

  // A new leg usually starts where the previous one ended.
  function addLeg() {
    let from = '';
    if (legs.length > 0) {
      from = legs[legs.length - 1].to.trim();
    }
    const leg = createRouteLeg(from);
    let focusPart: 'from' | 'to' = 'from';
    if (from) {
      focusPart = 'to';
    }
    pendingFocus.current = legFieldId(prefix, leg.key, focusPart);
    onChange([...legs, leg], '');
  }

  function removeLeg(key: number) {
    const remaining: RouteLegDraft[] = [];
    let nextKey = 0;
    let found = false;
    for (const leg of legs) {
      if (leg.key === key) {
        found = true;
      } else {
        remaining.push(leg);
        if (found && nextKey === 0) {
          nextKey = leg.key;
        }
      }
    }
    // Focus moves to the next row, or to the add button when there is none.
    pendingFocus.current = ADD_BUTTON_TARGET;
    if (nextKey !== 0) {
      pendingFocus.current = legFieldId(prefix, nextKey, 'from');
    }
    onChange(remaining, '');
  }

  let head = null;
  if (legs.length > 0) {
    let distanceHead = null;
    if (withDistance) {
      distanceHead = <span>Kilometrit</span>;
    }
    head = (
      <div className="visit-legs__head" aria-hidden="true">
        <span>#</span>
        <span>Lähtöpaikka</span>
        <span />
        <span>Määränpää</span>
        {distanceHead}
        <span />
      </div>
    );
  }

  let listClassName = 'visit-legs';
  if (withDistance) {
    listClassName = 'visit-legs visit-legs--distance';
  }

  return (
    <div className={listClassName}>
      <datalist id={placesId}>
        {LOCATION_SUGGESTIONS.map((place) => (
          <option key={place} value={place} />
        ))}
      </datalist>
      {head}
      <ol className="visit-legs__list">
        {legs.map((leg, index) => {
          const number = index + 1;
          const fromId = legFieldId(prefix, leg.key, 'from');
          const toId = legFieldId(prefix, leg.key, 'to');
          const distanceId = legFieldId(prefix, leg.key, 'distance');
          let distance = null;
          if (withDistance) {
            distance = (
              <LegInput
                id={distanceId}
                label={`${rowName} ${number}: kilometrit`}
                value={leg.distance}
                error={errors[distanceId]}
                placeholder="km"
                className="visit-legs__distance"
                numeric
                onChange={(value) => changeLeg(leg.key, 'distance', value)}
              />
            );
          }
          return (
            <li className="visit-legs__row" key={leg.key}>
              <span className="visit-legs__number" aria-hidden="true">
                {number}
              </span>
              <LegInput
                id={fromId}
                label={`${rowName} ${number}: lähtöpaikka`}
                value={leg.from}
                error={errors[fromId]}
                placeholder="Lähtöpaikka"
                className="visit-legs__from"
                list={placesId}
                onChange={(value) => changeLeg(leg.key, 'from', value)}
              />
              <ArrowRight className="visit-legs__arrow" aria-hidden="true" />
              <LegInput
                id={toId}
                label={`${rowName} ${number}: määränpää`}
                value={leg.to}
                error={errors[toId]}
                placeholder="Määränpää"
                className="visit-legs__to"
                list={placesId}
                onChange={(value) => changeLeg(leg.key, 'to', value)}
              />
              {distance}
              <button
                type="button"
                className="visit-legs__remove"
                aria-label={`Poista ${rowName.toLowerCase()} ${number}`}
                title={`Poista ${rowName.toLowerCase()} ${number}`}
                onClick={() => removeLeg(leg.key)}
              >
                <Trash2 aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ol>
      <button type="button" className="visit-legs__add" ref={addRef} onClick={addLeg}>
        <Plus aria-hidden="true" />
        {addLabel}
      </button>
    </div>
  );
}
