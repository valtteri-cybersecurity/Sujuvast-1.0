import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { CalendarDays, CircleCheck, Clock3, Euro, Layers3, MessageSquare, Settings, UserRound } from 'lucide-react';
import { Button } from '../../components/Button';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type {
  ClientOption,
  FieldErrors,
  PlanExtras,
  PlannedRoute,
  PlannedVisitRequest,
  RouteSelection,
  VisitDraft,
  VisitErrors,
  VisitOptions,
} from '../../types/visit';
import { DateSelector } from './components/DateSelector';
import { DisclosureButton } from './components/DisclosureButton';
import { NoteField } from './components/NoteField';
import { PriceField } from './components/PriceField';
import { SelectField } from './components/SelectField';
import { TimePairField } from './components/TimePairField';
import { TripFields } from './components/TripFields';
import { VisitSection } from './components/VisitSection';
import { VisitSummary } from './components/VisitSummary';
import { focusFirstInvalid, revealPanel } from './formFocus';
import { automaticRoute, placeErrors, toPlannedRoute } from './routeRules';
import type { PlaceMenu } from './usePlaces';
import { useRouteOptions } from './useRouteOptions';
import { getVisitErrorMessage } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';
import {
  PRIORITY_CHOICES,
  buildDetailedVisit,
  calculatePlannedMinutes,
  createEmptyRouteSelection,
  formatPriceInput,
  resolveVisitDate,
} from './visitRules';

// In the order the fields are shown, so that the first invalid one gets the focus.
const fieldIds = {
  clientId: 'visit-client',
  serviceId: 'visit-service',
  price: 'visit-price',
  otherDate: 'visit-date',
  startTime: 'visit-start',
  endTime: 'visit-end',
  description: 'visit-description',
  note: 'visit-note',
};

const TRIP_ID = 'plan-trip';
const ROUTE_PREFIX = 'stop';

function findClient(options: VisitOptions, clientId: string): ClientOption | null {
  for (const client of options.clients) {
    if (String(client.id) === clientId) {
      return client;
    }
  }
  return null;
}

interface DetailedEntryFormProps {
  gateway: VisitGateway;
  options: VisitOptions;
  draft: VisitDraft;
  extras: PlanExtras;
  saveError: VisitErrorKind | null;
  isSaving: boolean;
  onChange: (changes: Partial<VisitDraft>) => void;
  onExtrasChange: (changes: Partial<PlanExtras>) => void;
  onSaveErrorChange: (kind: VisitErrorKind | null) => void;
  /** The route is a copy of the chosen one, or null when none is chosen. */
  onSave: (request: PlannedVisitRequest, route: PlannedRoute | null) => void;
  places: PlaceMenu;
}

export function DetailedEntryForm({
  gateway,
  options,
  draft,
  extras,
  saveError,
  isSaving,
  onChange,
  onExtrasChange,
  onSaveErrorChange,
  onSave,
  places,
}: DetailedEntryFormProps) {
  const isCompact = useCompactLayout();
  const [errors, setErrors] = useState<VisitErrors>({});
  const [routeErrors, setRouteErrors] = useState<FieldErrors>({});
  const [isOptionsOpen, setIsOptionsOpen] = useState(false);
  const needsCheck = saveError === 'unknown-outcome';
  const optionsExpanded = isOptionsOpen;
  const actionsRef = useRef<HTMLDivElement>(null);
  const client = findClient(options, draft.clientId);
  let clientId: number | null = null;
  if (client) {
    clientId = client.id;
  }
  const routes = useRouteOptions(gateway, clientId, null);
  const route = extras.route;

  // A save error above the button can push it below the screen, so the button and the error
  // are brought back into view, as in quick entry.
  useEffect(() => {
    const actions = actionsRef.current;
    if (saveError && actions && typeof actions.scrollIntoView === 'function') {
      actions.scrollIntoView({ block: 'nearest' });
    }
  }, [saveError]);

  // The default route of the client is offered once the routes are known.
  useEffect(() => {
    if (route.origin !== 'none' || !routes.isReady || routes.clientRoutes === null) {
      return;
    }
    const offered = automaticRoute(null, routes.clientRoutes, routes.ownRoutes);
    if (offered) {
      onExtrasChange({ route: offered });
    } else {
      onExtrasChange({ route: { ...route, origin: 'auto' } });
    }
  }, [route, routes.isReady, routes.clientRoutes, routes.ownRoutes, onExtrasChange]);

  function changeRoute(selection: RouteSelection, editedFieldId: string) {
    const remaining: FieldErrors = { ...routeErrors };
    delete remaining[editedFieldId];
    setRouteErrors(remaining);
    onExtrasChange({ route: selection });
  }

  /** Turned off, the route is hidden and not kept. Turned on, the home visit is chosen again. */
  function toggleTrip(checked: boolean) {
    setRouteErrors({});
    const changes: Partial<PlanExtras> = { tripOn: checked };
    if (checked) {
      changes.route = { ...createEmptyRouteSelection() };
      if (routes.clientRoutes !== null) {
        const offered = automaticRoute(null, routes.clientRoutes, routes.ownRoutes);
        if (offered) {
          changes.route = offered;
        } else {
          changes.route = { ...createEmptyRouteSelection(), origin: 'auto' };
        }
      }
    }
    onExtrasChange(changes);
  }

  // An error disappears as soon as its field is edited.
  function changeField(changes: Partial<VisitDraft>) {
    const remaining: Record<string, string | undefined> = { ...errors };
    for (const field of Object.keys(changes)) {
      delete remaining[field];
    }
    setErrors(remaining);
    onChange(changes);
  }

  function changeDescription(description: string) {
    const remaining: VisitErrors = { ...errors };
    delete remaining.description;
    setErrors(remaining);
    onExtrasChange({ description });
  }

  function toggleOptions() {
    if (!optionsExpanded) {
      revealPanel('visit-options-panel');
    }
    setIsOptionsOpen(!optionsExpanded);
  }

  function selectService(serviceId: string) {
    let price = '';
    for (const service of options.services) {
      if (String(service.id) === serviceId) {
        price = formatPriceInput(service.defaultHourlyRate);
      }
    }
    changeField({ serviceId, price });
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (isSaving || needsCheck) {
      return;
    }
    onSaveErrorChange(null);

    const result = buildDetailedVisit(draft, extras, options.services, new Date());
    setErrors(result.errors);
    let foundRouteErrors: FieldErrors = {};
    if (extras.tripOn) {
      foundRouteErrors = placeErrors(route, ROUTE_PREFIX);
    }
    setRouteErrors(foundRouteErrors);
    if (!result.request || Object.keys(foundRouteErrors).length > 0) {
      // An error inside the additional options opens them, so that it can be seen.
      if (result.errors.description) {
        setIsOptionsOpen(true);
      }
      const errorsById: Record<string, string | undefined> = {};
      for (const [field, id] of Object.entries(fieldIds)) {
        errorsById[id] = result.errors[field as keyof VisitErrors];
      }
      for (const [id, message] of Object.entries(foundRouteErrors)) {
        errorsById[id] = message;
      }
      // On every layout the route and the additional options follow the times, and the note
      // comes last, as they are shown.
      const routeIds = Object.keys(foundRouteErrors);
      const allIds = Object.values(fieldIds);
      const timeIds = allIds.slice(0, 6);
      const order = [...timeIds, ...routeIds, fieldIds.description, fieldIds.note];
      focusFirstInvalid(order, errorsById);
      return;
    }
    // Only a route the user chose is kept with the plan; the default home visit is offered anyway.
    let plannedRoute = null;
    if (extras.tripOn && route.origin === 'user') {
      plannedRoute = toPlannedRoute(route, routes.clientRoutes, routes.ownRoutes);
    }
    onSave(result.request, plannedRoute);
  }

  // A wide screen keeps the price in its place on the row of the client and the service, usable
  // once a service is chosen. A compact screen shows it beside the chosen service.
  let priceField = null;
  if (draft.serviceId || !isCompact) {
    priceField = (
      <PriceField
        value={draft.price}
        error={errors.price}
        disabled={!draft.serviceId}
        icon={Euro}
        onChange={(price) => changeField({ price })}
      />
    );
  }

  const plannedMinutes = calculatePlannedMinutes(resolveVisitDate(draft, new Date()), draft.startTime, draft.endTime);
  // Tulos is counted from the price of the form, as it will be saved with the plan.
  const summary = <VisitSummary minutes={plannedMinutes} price={draft.price} />;

  let descriptionDescribedBy: string | undefined;
  let descriptionError = null;
  if (errors.description) {
    descriptionDescribedBy = `${fieldIds.description}-error`;
    descriptionError = (
      <p className="form-field__error" id={descriptionDescribedBy} role="alert">
        {errors.description}
      </p>
    );
  }

  let saveErrorMessage = null;
  if (saveError) {
    saveErrorMessage = <StatusBanner variant="error" message={getVisitErrorMessage(saveError)} />;
  }

  let acknowledgeButton = null;
  if (needsCheck) {
    acknowledgeButton = (
      <Button variant="secondary" onClick={() => onSaveErrorChange(null)}>
        Olen tarkistanut, yritän uudelleen
      </Button>
    );
  }

  let saveLabel = 'Tallenna käynti';
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }

  const selection = (
    <div className="visit-form__selection">
      <VisitSection title="Asiakas" icon={UserRound} className="visit-section--client">
        <SelectField
          id={fieldIds.clientId}
          label="Asiakas"
          placeholder="Valitse asiakas"
          value={draft.clientId}
          options={options.clients}
          error={errors.clientId}
          onChange={(clientId) => changeField({ clientId })}
        />
      </VisitSection>

      <VisitSection title="Palvelu" icon={Layers3} className="visit-section--service">
        <div className="visit-form__service">
          <SelectField
            id={fieldIds.serviceId}
            label="Palvelu"
            placeholder="Valitse palvelu"
            value={draft.serviceId}
            options={options.services}
            error={errors.serviceId}
            onChange={selectService}
          />
          {priceField}
        </div>
      </VisitSection>
    </div>
  );

  const dateSection = (
    <VisitSection title="Suunniteltu ajankohta" icon={CalendarDays} className="visit-section--date">
      <DateSelector
        choice={draft.dateChoice}
        otherDate={draft.otherDate}
        error={errors.otherDate}
        onChoice={(dateChoice) => changeField({ dateChoice })}
        onOtherDate={(otherDate) => changeField({ otherDate })}
      />
    </VisitSection>
  );

  // The same shared time choices as in quick entry. A compact screen shows Kesto and Tulos
  // below the times; a wide screen shows them with Kirjaa matka and the additional options.
  let timeSummary = null;
  if (isCompact) {
    timeSummary = summary;
  }
  const timeSection = (
    <VisitSection title="Kellonaika" icon={Clock3} className="visit-section--time visit-plan__times">
      <TimePairField
        id="visit-times"
        start={{
          id: fieldIds.startTime,
          label: 'Alkamisaika',
          value: draft.startTime,
          error: errors.startTime,
          onChange: (startTime) => changeField({ startTime }),
        }}
        end={{
          id: fieldIds.endTime,
          label: 'Päättymisaika',
          value: draft.endTime,
          error: errors.endTime,
          onChange: (endTime) => changeField({ endTime }),
        }}
      />
      {timeSummary}
    </VisitSection>
  );

  let area = '';
  if (client && client.travel) {
    area = client.travel.area;
  }

  // Kirjaa matka with the route right below it, outside the additional options.
  const tripFields = (
    <div className="visit-plan__trip">
      <TripFields
        checkboxId={TRIP_ID}
        prefix={ROUTE_PREFIX}
        checked={extras.tripOn}
        onToggle={toggleTrip}
        routes={routes}
        selection={route}
        errors={routeErrors}
        hasClient={client !== null}
        clients={options.clients}
        places={places}
        area={area}
        showSaveAsStandard
        onChange={changeRoute}
      />
    </div>
  );

  const optionsToggle = (
    <DisclosureButton
      id="visit-options-toggle"
      controls="visit-options-panel"
      label="Lisävalinnat"
      icon={Settings}
      isExpanded={optionsExpanded}
      onToggle={toggleOptions}
    />
  );

  const optionsPanel = (
    <div id="visit-options-panel" className="visit-options" hidden={!optionsExpanded}>
      <div className="form-field">
        <label className="form-field__label" htmlFor="visit-priority">
          Kiireellisyys
        </label>
        <select
          id="visit-priority"
          className="visit-control"
          value={String(extras.priority)}
          onChange={(event) => onExtrasChange({ priority: Number(event.target.value) })}
        >
          {PRIORITY_CHOICES.map((choice) => (
            <option key={choice.value} value={String(choice.value)}>
              {choice.label}
            </option>
          ))}
        </select>
      </div>
      <div className="form-field">
        <label className="form-field__label" htmlFor={fieldIds.description}>
          Työn kuvaus
        </label>
        <textarea
          id={fieldIds.description}
          className="visit-control visit-options__text"
          rows={3}
          value={extras.description}
          aria-invalid={Boolean(errors.description)}
          aria-describedby={descriptionDescribedBy}
          onChange={(event) => changeDescription(event.target.value)}
        />
        {descriptionError}
      </div>
    </div>
  );

  const noteSection = (
    <VisitSection title="Muistiinpanot" icon={MessageSquare} className="visit-section--note">
      <NoteField value={draft.note} error={errors.note} showHint={false} onChange={(note) => changeField({ note })} />
    </VisitSection>
  );

  const actions = (
    <div className="visit-form__actions" ref={actionsRef}>
      {acknowledgeButton}
      <Button type="submit" icon={CircleCheck} className="visit-form__save" disabled={isSaving || needsCheck}>
        {saveLabel}
      </Button>
    </div>
  );

  const extraOptions = (
    <div className="visit-plan__options">
      {optionsToggle}
      {optionsPanel}
    </div>
  );

  let groupSummary = null;
  if (!isCompact) {
    groupSummary = summary;
  }

  // Both layouts render the same parts in the same places, so that a route being edited is
  // kept when the screen turns between them. A phone shows the parts one below the other, with
  // the additional options and the note side by side. A wide screen puts the day beside the
  // times as in quick entry, then Kesto and Tulos, Kirjaa matka with the route and the
  // additional options together, and the note below them. The fieldset locks every field while
  // a save is in progress, so that nothing typed then is lost.
  return (
    <form className="visit-form visit-planning visit-plan" onSubmit={handleSubmit} noValidate aria-label="Laajanäkymä">
      <fieldset className="visit-form__lock" disabled={isSaving}>
        <legend className="sr-only">Käynnin tiedot</legend>
        {selection}
        <div className="visit-when">
          {dateSection}
          {timeSection}
        </div>
        <div className="visit-plan__summary">
          {groupSummary}
          {tripFields}
          <div className="visit-plan__more">
            {extraOptions}
            {noteSection}
          </div>
        </div>
      </fieldset>
      {saveErrorMessage}
      {actions}
    </form>
  );
}
