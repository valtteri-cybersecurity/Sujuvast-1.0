import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowDown, ArrowRight, ArrowUp, CircleCheck, Info, ListOrdered, Plus, Route, Trash2, UserRound, X } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormSection } from '../../components/FormSection';
import { InfoList } from '../../components/InfoList';
import { StatusBanner } from '../../components/StatusBanner';
import type { FieldErrors, RouteLegDraft, SavedPlace, SavedRoute, SavedRouteLeg } from '../../types/visit';
import { DetailHeader } from '../directory/DetailHeader';
import { SAVE_ERROR_MESSAGE } from '../directory/directoryRules';
import { TextField } from '../directory/TextField';
import { CheckboxField } from '../visits/components/CheckboxField';
import { legFieldId } from '../visits/completionRules';
import { focusFirstInvalid } from '../visits/formFocus';
import { describeTotal, placeFieldId, totalOfDraftLegs } from '../visits/routeRules';
import type { DistanceLookup } from '../visits/routeRules';
import { SearchSelect } from './SearchSelect';
import {
  ROUTE_LEG_PREFIX,
  ROUTE_PREFIX,
  addStop,
  buildRouteRequest,
  findRouteClient,
  moveStop,
  removeStop,
  replaceClientPlace,
  routeChain,
  routeFieldIds,
  routeFieldOrder,
  routePlaceChoices,
  withPlaces,
} from './routeRegisterRules';
import type { PlaceChoice, RouteDraft } from './routeRegisterRules';
import type { RouteClient, RouteRequest } from './routeGateway';

// Marks the add button as the next focus target; every other target is an element id.
const ADD_STOP_ID = 'route-add-stop';
const RETURN_ID = 'route-return';

interface RouteFormProps {
  /** Null for a new route. */
  route: SavedRoute | null;
  initial: RouteDraft;
  clients: RouteClient[];
  places: SavedPlace[];
  distance: DistanceLookup;
  exampleDistances: boolean;
  back: { to: string; label: string } | null;
  isSaving: boolean;
  saveFailed: boolean;
  onSave: (request: RouteRequest) => void;
  onCancel: () => void;
  /** Tells whether the form differs from what it was opened with. */
  onDirtyChange: (dirty: boolean) => void;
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
 * The one form of client and own routes: the type, the client, the name, the places in order
 * with buttons to add, remove and move the stops, the return and the kilometres of each leg.
 * The kilometres follow the places when an example distance is known and can always be typed.
 * The home visit of a client keeps its name and places; only its kilometres can be changed.
 */
export function RouteForm({
  route,
  initial,
  clients,
  places,
  distance,
  exampleDistances,
  back,
  isSaving,
  saveFailed,
  onSave,
  onCancel,
  onDirtyChange,
}: RouteFormProps) {
  const [draft, setDraft] = useState<RouteDraft>(initial);
  const [errors, setErrors] = useState<FieldErrors>({});

  // The form tells the page when it has changes, and that it has none once it is closed.
  const [openedWith] = useState(() => draftSignature(draft));
  const isDirty = draftSignature(draft) !== openedWith;
  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  // Adding, removing or moving a stop changes the rows, so focus is moved after the render.
  const pendingFocus = useRef('');
  // The legs taken out while the form is open, newest first.
  const droppedLegs = useRef<RouteLegDraft[]>([]);
  const isHomeVisit = route !== null && route.isDefault;
  const isNew = route === null;

  useEffect(() => {
    if (pendingFocus.current) {
      document.getElementById(pendingFocus.current)?.focus();
      pendingFocus.current = '';
    }
  });

  function update(next: RouteDraft, editedIds: string[]) {
    setDraft(next);
    const remaining: FieldErrors = { ...errors };
    for (const id of editedIds) {
      delete remaining[id];
    }
    setErrors(remaining);
  }

  function changePlaces(nextPlaces: string[], includeReturn: boolean, editedIds: string[]) {
    // The ids of the places and legs move with the rows, so their errors are checked again on saving.
    const ids = [...editedIds];
    for (let index = 0; index < draft.places.length; index += 1) {
      ids.push(placeFieldId(ROUTE_PREFIX, index));
    }
    const next = withPlaces(draft, nextPlaces, includeReturn, distance);
    // A leg that falls out, for example the return, comes back with the kilometres it had.
    const legs: RouteLegDraft[] = [];
    for (const nextLeg of next.legs) {
      let isNew = true;
      for (const leg of draft.legs) {
        if (leg.from === nextLeg.from && leg.to === nextLeg.to) {
          isNew = false;
        }
      }
      let restored: RouteLegDraft | null = null;
      if (isNew) {
        for (const dropped of droppedLegs.current) {
          if (restored === null && dropped.from === nextLeg.from && dropped.to === nextLeg.to) {
            restored = dropped;
          }
        }
      }
      if (restored) {
        legs.push({ ...nextLeg, distance: restored.distance });
      } else {
        legs.push(nextLeg);
      }
    }
    for (const leg of draft.legs) {
      let kept = false;
      for (const nextLeg of next.legs) {
        if (nextLeg.from === leg.from && nextLeg.to === leg.to) {
          kept = true;
        }
      }
      if (!kept) {
        droppedLegs.current.unshift(leg);
      }
    }
    update({ ...next, legs }, ids);
  }

  function chooseKind(kind: 'client' | 'own') {
    if (!isNew || kind === draft.kind) {
      return;
    }
    update({ ...draft, kind }, [routeFieldIds.client, routeFieldIds.name]);
  }

  function chooseClient(value: string) {
    let next: RouteClient | null = null;
    for (const client of clients) {
      if (String(client.id) === value) {
        next = client;
      }
    }
    if (!next) {
      return;
    }
    const previous = findRouteClient(clients, draft.clientId);
    let previousName = '';
    if (previous) {
      previousName = previous.name;
    }
    let nextPlaces = replaceClientPlace(draft.places, previousName, next.name);
    const last = nextPlaces.length - 1;
    if (!nextPlaces[last].trim()) {
      nextPlaces = [...nextPlaces];
      nextPlaces[last] = next.name;
    }
    const withClient = { ...draft, clientId: next.id };
    const legs = withPlaces(withClient, nextPlaces, draft.includeReturn, distance);
    update(legs, [routeFieldIds.client, placeFieldId(ROUTE_PREFIX, last)]);
  }

  function choosePlace(index: number, value: string) {
    const nextPlaces = [...draft.places];
    nextPlaces[index] = value;
    changePlaces(nextPlaces, draft.includeReturn, [placeFieldId(ROUTE_PREFIX, index)]);
  }

  function addStopRow() {
    const position = draft.places.length - 1;
    pendingFocus.current = placeFieldId(ROUTE_PREFIX, position);
    changePlaces(addStop(draft.places), draft.includeReturn, []);
  }

  function removeStopRow(index: number) {
    const nextPlaces = removeStop(draft.places, index);
    // Focus goes to the stop that took the place of the removed one, or to the add button.
    pendingFocus.current = ADD_STOP_ID;
    if (index < nextPlaces.length - 1) {
      pendingFocus.current = `${placeFieldId(ROUTE_PREFIX, index)}-remove`;
    }
    changePlaces(nextPlaces, draft.includeReturn, []);
  }

  function moveStopRow(index: number, offset: number) {
    const nextPlaces = moveStop(draft.places, index, offset);
    const target = index + offset;
    const lastStop = draft.places.length - 2;
    // The focus follows the moved stop; at the end of the stops it moves to the other button.
    let direction = 'up';
    if (offset > 0) {
      direction = 'down';
    }
    if (target === 1 && direction === 'up') {
      direction = 'down';
    }
    if (target === lastStop && direction === 'down') {
      direction = 'up';
    }
    if (lastStop === 1) {
      direction = 'remove';
    }
    pendingFocus.current = `${placeFieldId(ROUTE_PREFIX, target)}-${direction}`;
    changePlaces(nextPlaces, draft.includeReturn, []);
  }

  function changeReturn(includeReturn: boolean) {
    changePlaces(draft.places, includeReturn, []);
  }

  function changeDistance(key: number, value: string) {
    const legs: RouteLegDraft[] = [];
    for (const leg of draft.legs) {
      if (leg.key === key) {
        legs.push({ ...leg, distance: value });
      } else {
        legs.push(leg);
      }
    }
    update({ ...draft, legs }, [legFieldId(ROUTE_LEG_PREFIX, key, 'distance')]);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const result = buildRouteRequest(draft, isHomeVisit);
    setErrors(result.errors);
    if (!result.request) {
      focusFirstInvalid(routeFieldOrder(draft), result.errors);
      return;
    }
    onSave(result.request);
  }

  let title = 'Uusi reitti';
  if (route) {
    title = 'Muokkaa reittiä';
  }
  let saveLabel = 'Tallenna reitti';
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }
  let saveError = null;
  if (saveFailed) {
    saveError = <StatusBanner variant="error" message={SAVE_ERROR_MESSAGE} />;
  }

  const client = findRouteClient(clients, draft.clientId);
  let clientName = '';
  if (client) {
    clientName = client.name;
  }

  // The type, the client and the name.
  let basics;
  if (isHomeVisit) {
    basics = (
      <InfoList
        rows={[
          { label: 'Reitin tyyppi', value: 'Asiakasreitti' },
          { label: 'Asiakas', value: clientName },
          { label: 'Reitin nimi', value: draft.name },
        ]}
      />
    );
  } else {
    const clientChoices: PlaceChoice[] = [];
    for (const option of clients) {
      clientChoices.push({ value: String(option.id), label: option.name, detail: '' });
    }
    let clientValue = '';
    if (draft.clientId !== null) {
      clientValue = String(draft.clientId);
    }
    let clientField = null;
    if (draft.kind === 'client') {
      clientField = (
        <SearchSelect
          id={routeFieldIds.client}
          label="Asiakas"
          value={clientValue}
          choices={clientChoices}
          placeholder="Valitse asiakas"
          error={errors[routeFieldIds.client]}
          onChange={chooseClient}
        />
      );
    }
    basics = (
      <>
        <div className="routes-type" role="group" aria-label="Reitin tyyppi">
          <span className="form-field__label routes-type__label" aria-hidden="true">
            Reitin tyyppi
          </span>
          <div className="routes-type__choices">
            <button
              type="button"
              className="routes-type__choice"
              aria-pressed={draft.kind === 'client'}
              disabled={!isNew && draft.kind !== 'client'}
              onClick={() => chooseKind('client')}
            >
              <UserRound aria-hidden="true" />
              Asiakasreitti
            </button>
            <button
              type="button"
              className="routes-type__choice"
              aria-pressed={draft.kind === 'own'}
              disabled={!isNew && draft.kind !== 'own'}
              onClick={() => chooseKind('own')}
            >
              <Route aria-hidden="true" />
              Oma reitti
            </button>
          </div>
        </div>
        <div className="routes-form__pair">
          {clientField}
          <TextField
            id={routeFieldIds.name}
            label="Reitin nimi"
            value={draft.name}
            error={errors[routeFieldIds.name]}
            required
            onChange={(name) => update({ ...draft, name }, [routeFieldIds.name])}
          />
        </div>
        <TextField
          id={routeFieldIds.description}
          label="Kuvaus"
          rows={2}
          value={draft.description}
          error={errors[routeFieldIds.description]}
          onChange={(description) => update({ ...draft, description }, [routeFieldIds.description])}
        />
      </>
    );
  }

  // The places in order. The home visit always goes from home to the client and back.
  let placeEditor;
  if (isHomeVisit) {
    placeEditor = <p className="routes-form__chain">{routeChain(draftLegsAsSaved(draft.legs))}</p>;
  } else {
    const choices = routePlaceChoices(clients, places, draft.places);
    const count = draft.places.length;
    placeEditor = (
      <>
        <ol className="routes-places">
          {draft.places.map((place, index) => {
            const id = placeFieldId(ROUTE_PREFIX, index);
            const label = placeLabel(index, count);
            const isStop = index > 0 && index < count - 1;
            let tools = null;
            if (isStop) {
              const lowered = label.toLocaleLowerCase('fi-FI');
              tools = (
                <div className="routes-places__tools">
                  <button
                    type="button"
                    id={`${id}-up`}
                    className="routes-icon-button"
                    aria-label={`Siirrä ${lowered} ylös`}
                    title="Siirrä ylös"
                    disabled={index === 1}
                    onClick={() => moveStopRow(index, -1)}
                  >
                    <ArrowUp aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    id={`${id}-down`}
                    className="routes-icon-button"
                    aria-label={`Siirrä ${lowered} alas`}
                    title="Siirrä alas"
                    disabled={index === count - 2}
                    onClick={() => moveStopRow(index, 1)}
                  >
                    <ArrowDown aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    id={`${id}-remove`}
                    className="routes-icon-button"
                    aria-label={`Poista ${lowered}`}
                    title="Poista"
                    onClick={() => removeStopRow(index)}
                  >
                    <Trash2 aria-hidden="true" />
                  </button>
                </div>
              );
            }
            return (
              <li className="routes-places__row" key={`${index}-${count}`}>
                <span className="routes-stops__number" aria-hidden="true">
                  {index + 1}
                </span>
                <SearchSelect
                  id={id}
                  label={label}
                  value={place}
                  choices={choices}
                  placeholder="Hae kohdetta"
                  error={errors[id]}
                  onChange={(value) => choosePlace(index, value)}
                />
                {tools}
              </li>
            );
          })}
        </ol>
        <div className="routes-places__more">
          <button type="button" id={ADD_STOP_ID} className="visit-legs__add" onClick={addStopRow}>
            <Plus aria-hidden="true" />
            Lisää välikohde
          </button>
          <CheckboxField
            id={RETURN_ID}
            label="Sisällytä paluumatka"
            checked={draft.includeReturn}
            onChange={changeReturn}
          />
        </div>
      </>
    );
  }

  let legList = <p className="directory-section__empty">Valitse lähtöpaikka ja määränpää.</p>;
  if (draft.legs.length > 0) {
    let exampleNote = null;
    if (exampleDistances) {
      exampleNote = <p className="visit-mode-note">Esimerkkietäisyydet, eivät karttapalvelun laskelmia.</p>;
    }
    legList = (
      <>
        <ol className="visit-route__legs routes-legs" aria-label="Matkaosuudet">
          {draft.legs.map((leg, index) => {
            const distanceId = legFieldId(ROUTE_LEG_PREFIX, leg.key, 'distance');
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
                  {`Osuus ${index + 1}: ${leg.from} – ${leg.to}, kilometrit`}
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
        <p className="routes-stops__total" aria-live="polite">
          <span>Yhteensä</span> <strong>{describeTotal(totalOfDraftLegs(draft.legs))}</strong>
        </p>
        {exampleNote}
      </>
    );
  }

  return (
    <form className="directory-form routes-form" aria-label={title} noValidate onSubmit={submit}>
      <DetailHeader icon={Route} title={title} back={back} />
      <fieldset className="directory-form__fields" disabled={isSaving}>
        <FormSection title="Perustiedot" icon={Info}>
          {basics}
        </FormSection>
        <FormSection title="Reitin kohteet (järjestyksessä)" icon={ListOrdered}>
          {placeEditor}
        </FormSection>
        <FormSection title="Matkaosuudet" icon={ArrowRight}>
          {legList}
        </FormSection>
      </fieldset>
      {saveError}
      <ActionBar>
        <Button variant="secondary" icon={X} onClick={onCancel} disabled={isSaving}>
          Peruuta
        </Button>
        <Button type="submit" variant="brand" icon={CircleCheck} disabled={isSaving}>
          {saveLabel}
        </Button>
      </ActionBar>
    </form>
  );
}

/** The draft without the row keys, which change when a row is made again with the same content. */
function draftSignature(draft: RouteDraft): string {
  const legs: Omit<RouteLegDraft, 'key'>[] = [];
  for (const leg of draft.legs) {
    legs.push({ from: leg.from, to: leg.to, distance: leg.distance });
  }
  return JSON.stringify({ ...draft, legs });
}

/** The rows as saved legs, for showing their places. */
function draftLegsAsSaved(legs: RouteLegDraft[]): SavedRouteLeg[] {
  const saved: SavedRouteLeg[] = [];
  for (const leg of legs) {
    saved.push({ from: leg.from, to: leg.to, distanceKm: null });
  }
  return saved;
}
