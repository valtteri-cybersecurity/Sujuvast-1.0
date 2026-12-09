import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Plus, Trash2 } from 'lucide-react';
import type { ErrandPlace, FieldErrors, RouteLegDraft, RouteSelection } from '../../../types/visit';
import { legFieldId } from '../completionRules';
import { describeTotal, legsForPlaces, placeFieldId, totalOfDraftLegs } from '../routeRules';
import type { PlaceMenu } from '../usePlaces';
import { AddPlacePanel } from './AddPlacePanel';
import { CheckboxField } from './CheckboxField';

// The menu value that opens the panel for a new errand place.
const ADD_PLACE = '__add__';

interface ManualRouteEditorProps {
  /** Starts the ids of the fields, for example trip-leg. */
  prefix: string;
  selection: RouteSelection;
  /** Home, the clients and the errand places, each by name. */
  placeNames: string[];
  places: PlaceMenu;
  /** The client's area for a place search, or empty. */
  area: string;
  errors: FieldErrors;
  /** The detailed view offers saving the route as a standard route, which is not available yet. */
  showSaveAsStandard: boolean;
  onChange: (selection: RouteSelection, editedFieldId: string) => void;
}

function placeLabel(index: number, count: number): string {
  if (index === 0) {
    return 'Lähtöpaikka';
  }
  if (index === count - 1) {
    return 'Määränpää';
  }
  return `Välikohde ${index}`;
}

/**
 * A route chosen place by place from menus of named places: it starts at home, may have
 * stops and returns to the start when asked. The kilometres follow the places when their
 * distances are known and can always be typed.
 */
export function ManualRouteEditor({
  prefix,
  selection,
  placeNames,
  places,
  area,
  errors,
  showSaveAsStandard,
  onChange,
}: ManualRouteEditorProps) {
  // The position whose menu asked for a new place, or null.
  const [adding, setAdding] = useState<number | null>(null);
  // A new or removed stop changes the menus, so focus is moved after the render.
  const pendingFocus = useRef('');
  const placeList = selection.places;

  useEffect(() => {
    if (pendingFocus.current) {
      document.getElementById(pendingFocus.current)?.focus();
      pendingFocus.current = '';
    }
  });

  /** A changed place makes a new route: the name of a copied route no longer fits it. */
  function changePlaces(nextPlaces: string[], includeReturn: boolean, editedId: string) {
    const legs = legsForPlaces(nextPlaces, includeReturn, selection.legs, places.distance);
    onChange(
      { ...selection, kind: 'manual', routeId: '', name: '', places: nextPlaces, includeReturn, legs, origin: 'user' },
      editedId,
    );
  }

  function choosePlace(index: number, value: string) {
    if (value === ADD_PLACE) {
      setAdding(index);
      return;
    }
    const nextPlaces = [...placeList];
    nextPlaces[index] = value;
    changePlaces(nextPlaces, selection.includeReturn, placeFieldId(prefix, index));
  }

  function addStop() {
    const nextPlaces = [...placeList];
    const position = nextPlaces.length - 1;
    nextPlaces.splice(position, 0, '');
    pendingFocus.current = placeFieldId(prefix, position);
    changePlaces(nextPlaces, selection.includeReturn, '');
  }

  function removeStop(index: number) {
    const nextPlaces: string[] = [];
    for (let position = 0; position < placeList.length; position += 1) {
      if (position !== index) {
        nextPlaces.push(placeList[position]);
      }
    }
    pendingFocus.current = placeFieldId(prefix, index);
    changePlaces(nextPlaces, selection.includeReturn, placeFieldId(prefix, index));
  }

  function changeReturn(includeReturn: boolean) {
    changePlaces(placeList, includeReturn, '');
  }

  function changeDistance(key: number, value: string) {
    const legs: RouteLegDraft[] = [];
    for (const leg of selection.legs) {
      if (leg.key === key) {
        legs.push({ ...leg, distance: value });
      } else {
        legs.push(leg);
      }
    }
    onChange({ ...selection, kind: 'manual', legs, origin: 'user' }, legFieldId(prefix, key, 'distance'));
  }

  async function addPlace(found: ErrandPlace | null, name: string) {
    await places.add(found, name);
    const index = adding;
    setAdding(null);
    if (index === null) {
      return;
    }
    const nextPlaces = [...placeList];
    nextPlaces[index] = name;
    pendingFocus.current = placeFieldId(prefix, index);
    changePlaces(nextPlaces, selection.includeReturn, placeFieldId(prefix, index));
  }

  function cancelAdding() {
    if (adding !== null) {
      pendingFocus.current = placeFieldId(prefix, adding);
    }
    setAdding(null);
  }

  const rows = placeList.map((place, index) => {
    const id = placeFieldId(prefix, index);
    const label = placeLabel(index, placeList.length);
    const error = errors[id];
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
    let emptyChoice = null;
    if (index > 0) {
      emptyChoice = <option value="">Valitse</option>;
    }
    let removeButton = null;
    if (index > 0 && index < placeList.length - 1) {
      removeButton = (
        <button
          type="button"
          className="visit-legs__remove"
          aria-label={`Poista ${label.toLocaleLowerCase('fi-FI')}`}
          title={`Poista ${label.toLocaleLowerCase('fi-FI')}`}
          onClick={() => removeStop(index)}
        >
          <Trash2 aria-hidden="true" />
        </button>
      );
    }
    let panel = null;
    if (adding === index) {
      panel = (
        <AddPlacePanel
          idPrefix={`${id}-new`}
          search={places.search}
          area={area}
          onAdd={addPlace}
          onCancel={cancelAdding}
        />
      );
    }
    return (
      <li className="visit-route__place" key={`${index}-${placeList.length}`}>
        <div className="form-field">
          <label className="form-field__label" htmlFor={id}>
            {label}
          </label>
          <div className="visit-route__place-row">
            <select
              id={id}
              className="visit-control"
              value={place}
              aria-invalid={Boolean(error)}
              aria-describedby={describedBy}
              onChange={(event) => choosePlace(index, event.target.value)}
            >
              {emptyChoice}
              {placeNames.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
              <option value={ADD_PLACE}>Lisää uusi kohde…</option>
            </select>
            {removeButton}
          </div>
          {errorMessage}
        </div>
        {panel}
      </li>
    );
  });

  let legList = null;
  if (selection.legs.length > 0) {
    let exampleNote = null;
    if (places.hasExampleDistances) {
      exampleNote = <p className="visit-mode-note">Esimerkkietäisyydet, eivät Google Maps -laskelmia.</p>;
    }
    legList = (
      <>
        <ol className="visit-route__legs" aria-label="Matkaosuudet">
          {selection.legs.map((leg, index) => {
            const distanceId = legFieldId(prefix, leg.key, 'distance');
            const error = errors[distanceId];
            let describedBy: string | undefined;
            let errorMessage = null;
            if (error) {
              describedBy = `${distanceId}-error`;
              errorMessage = (
                <p className="form-field__error" id={describedBy} role="alert">
                  {error}
                </p>
              );
            }
            return (
              <li className="visit-route__leg" key={leg.key}>
                <span className="visit-route__leg-places">
                  {leg.from}
                  <ArrowRight aria-hidden="true" />
                  {leg.to}
                </span>
                <label className="sr-only" htmlFor={distanceId}>
                  {`Osuus ${index + 1}: kilometrit`}
                </label>
                <input
                  id={distanceId}
                  className="visit-control visit-route__km"
                  type="text"
                  inputMode="decimal"
                  autoComplete="off"
                  maxLength={12}
                  placeholder="km"
                  value={leg.distance}
                  aria-invalid={Boolean(error)}
                  aria-describedby={describedBy}
                  onChange={(event) => changeDistance(leg.key, event.target.value)}
                />
                {errorMessage}
              </li>
            );
          })}
        </ol>
        <p className="visit-duration visit-route__total">
          <span>Yhteensä</span> <strong>{describeTotal(totalOfDraftLegs(selection.legs))}</strong>
        </p>
        {exampleNote}
      </>
    );
  }

  let saveAsStandard = null;
  if (showSaveAsStandard) {
    saveAsStandard = (
      <CheckboxField
        id={`${prefix}-save-route`}
        label="Tallenna vakioreitiksi"
        checked={false}
        disabled
        hint="Vakioreittien tallennus ei ole vielä käytössä."
        onChange={() => undefined}
      />
    );
  }

  return (
    <div className="visit-route__manual">
      <ol className="visit-route__places">{rows}</ol>
      <div className="visit-route__tools">
        <button type="button" className="visit-legs__add" onClick={addStop}>
          <Plus aria-hidden="true" />
          Lisää välikohde
        </button>
        <CheckboxField
          id={`${prefix}-return`}
          label="Paluu lähtöpaikkaan"
          checked={selection.includeReturn}
          onChange={changeReturn}
        />
      </div>
      {legList}
      {saveAsStandard}
    </div>
  );
}
