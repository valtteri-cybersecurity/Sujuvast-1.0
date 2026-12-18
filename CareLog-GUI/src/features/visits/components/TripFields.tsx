import type { ReactNode } from 'react';
import { Button } from '../../../components/Button';
import { StatusBanner } from '../../../components/StatusBanner';
import type { ClientOption, FieldErrors, RouteSelection } from '../../../types/visit';
import {
  MANUAL_CHOICE,
  chosenSavedRoute,
  copiedRoute,
  findSavedRoute,
  placeNamesFor,
  routeChoiceValue,
  routeDetailParts,
  routeTitle,
} from '../routeRules';
import type { PlaceMenu } from '../usePlaces';
import type { RouteOptions } from '../useRouteOptions';
import { getVisitErrorMessage } from '../visitGateway';
import { CheckboxField } from './CheckboxField';
import { ManualRouteEditor } from './ManualRouteEditor';

interface TripFieldsProps {
  /** The id of the Kirjaa matka box. */
  checkboxId: string;
  /** Starts the ids of the manual route, for example trip-leg. */
  prefix: string;
  checked: boolean;
  onToggle: (checked: boolean) => void;
  routes: RouteOptions;
  selection: RouteSelection;
  errors: FieldErrors;
  /** False while no client is known, so that no client route can be loaded. */
  hasClient: boolean;
  clients: ClientOption[];
  places: PlaceMenu;
  /** The client's area for a place search, or empty. */
  area: string;
  showSaveAsStandard: boolean;
  onChange: (selection: RouteSelection, editedFieldId: string) => void;
  /** Shown below the route while travel is recorded, for example warnings. */
  children?: ReactNode;
}

/**
 * Kirjaa matka with the route right below it. Checked, the route menu shows the chosen
 * route and its total; the stops and kilometres appear only for a manual route. Unchecked,
 * nothing about travel is shown.
 */
export function TripFields({
  checkboxId,
  prefix,
  checked,
  onToggle,
  routes,
  selection,
  errors,
  hasClient,
  clients,
  places,
  area,
  showSaveAsStandard,
  onChange,
  children,
}: TripFieldsProps) {
  const routeId = `${checkboxId}-route`;

  function chooseRoute(value: string) {
    if (value === MANUAL_CHOICE) {
      if (selection.kind === 'manual') {
        return;
      }
      // A saved route becomes an editable copy; the saved route itself never changes.
      const saved = chosenSavedRoute(selection, routes.clientRoutes, routes.ownRoutes);
      if (saved) {
        onChange(copiedRoute(routeTitle(saved), saved.id, saved.legs), routeId);
      } else {
        onChange({ ...selection, kind: 'manual', routeId: '', origin: 'user' }, routeId);
      }
      return;
    }
    const separator = value.indexOf(':');
    if (separator < 0) {
      return;
    }
    const kind = value.slice(0, separator);
    const id = value.slice(separator + 1);
    if (kind === 'client' && findSavedRoute(routes.clientRoutes, id)) {
      onChange({ ...selection, kind: 'client', routeId: id, origin: 'user' }, routeId);
    } else if (kind === 'own' && findSavedRoute(routes.ownRoutes, id)) {
      onChange({ ...selection, kind: 'own', routeId: id, origin: 'user' }, routeId);
    }
  }

  let total = '';
  const detail = routeDetailParts(selection, routes.clientRoutes, routes.ownRoutes);
  if (checked && detail) {
    total = detail.km;
  }

  let routeMenu = null;
  let loadProblem = null;
  let editor = null;
  if (checked) {
    const value = routeChoiceValue(selection);
    let emptyChoice = null;
    if (!value) {
      emptyChoice = <option value="">Valitse reitti</option>;
    }
    let loadingChoice = null;
    if (hasClient && routes.clientRoutes === null && !routes.clientError) {
      loadingChoice = (
        <option value="" disabled>
          Haetaan reittejä…
        </option>
      );
    }
    let clientChoices: ReactNode[] = [];
    if (routes.clientRoutes) {
      clientChoices = routes.clientRoutes.map((route) => (
        <option key={route.id} value={`client:${route.id}`}>
          {routeTitle(route)}
        </option>
      ));
    }
    let ownChoices = null;
    if (routes.ownRoutes && routes.ownRoutes.length > 0) {
      ownChoices = (
        <optgroup label="Omat reitit">
          {routes.ownRoutes.map((route) => (
            <option key={route.id} value={`own:${route.id}`}>
              {routeTitle(route)}
            </option>
          ))}
        </optgroup>
      );
    }
    routeMenu = (
      <div className="visit-trip__route">
        <label className="sr-only" htmlFor={routeId}>
          Reitti
        </label>
        <select
          id={routeId}
          className="visit-control"
          value={value}
          onChange={(event) => chooseRoute(event.target.value)}
        >
          {emptyChoice}
          {loadingChoice}
          {clientChoices}
          {ownChoices}
          <option value={MANUAL_CHOICE}>Manuaalinen reitti</option>
        </select>
      </div>
    );

    if (routes.clientError) {
      loadProblem = (
        <div className="visit-picks__status">
          <StatusBanner variant="error" message={getVisitErrorMessage(routes.clientError)} />
          <Button variant="secondary" onClick={routes.reloadClient}>
            Yritä uudelleen
          </Button>
        </div>
      );
    }

    if (selection.kind === 'manual') {
      editor = (
        <ManualRouteEditor
          prefix={prefix}
          selection={selection}
          placeNames={placeNamesFor(clients, places.errandPlaces, selection)}
          places={places}
          area={area}
          errors={errors}
          showSaveAsStandard={showSaveAsStandard}
          onChange={onChange}
        />
      );
    }
  }

  let confirmError = null;
  if (errors[checkboxId]) {
    confirmError = (
      <p className="form-field__error" id={`${checkboxId}-error`} role="alert">
        {errors[checkboxId]}
      </p>
    );
  }

  let extra = null;
  if (checked) {
    extra = children;
  }

  return (
    <div className="visit-trip">
      <div className="visit-trip__row">
        <CheckboxField
          id={checkboxId}
          label="Kirjaa matka"
          checked={checked}
          detail={total}
          className="visit-check-field--inline"
          onChange={onToggle}
        />
        {routeMenu}
      </div>
      {confirmError}
      {loadProblem}
      {editor}
      {extra}
    </div>
  );
}
