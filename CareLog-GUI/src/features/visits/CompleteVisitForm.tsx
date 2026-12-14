import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { CircleCheck, Clock3, ListChecks, MessageSquare, Settings } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormGrid } from '../../components/FormGrid';
import { FormSection } from '../../components/FormSection';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type {
  CompletedVisitRequest,
  CompletionDraft,
  FieldErrors,
  ManualCompletionDraft,
  PlannedVisitSummary,
  RouteLegDraft,
  RouteSelection,
  VisitCompletionRequest,
  VisitOptions,
  VisitTripRequest,
} from '../../types/visit';
import { CheckboxField } from './components/CheckboxField';
import { DisclosureButton } from './components/DisclosureButton';
import { ExtraCostsEditor } from './components/ExtraCostsEditor';
import { ManualVisitFields } from './components/ManualVisitFields';
import { MomentFields } from './components/MomentFields';
import { NoteField } from './components/NoteField';
import { PlannedVisitPicker } from './components/PlannedVisitPicker';
import { VisitReceiptsSection } from '../receipts/VisitReceiptsSection';
import { TimeField } from './components/TimeField';
import { TripFields } from './components/TripFields';
import { VisitSummary } from './components/VisitSummary';
import {
  TRIP_PREFIX,
  buildCompletion,
  calculateActualMinutes,
  completionFieldIds,
  defaultEnd,
  defaultEndWithInstant,
  describePlannedVisit,
  legFieldId,
  prefillFromVisit,
  withoutRemovedLegErrors,
} from './completionRules';
import { focusFirstInvalid, revealPanel } from './formFocus';
import {
  buildManualCompletion,
  calculateManualMinutes,
  clientDefaults,
  countFilledCosts,
  findSamePlannedVisit,
  manualDefaultEnd,
  manualFieldIds,
} from './manualRules';
import { automaticRoute, chosenOwnRoute, placeErrors, placeFieldId, routeDetail, selectedTripLegs } from './routeRules';
import type { PlaceMenu } from './usePlaces';
import { usePlannedVisits } from './usePlannedVisits';
import { useRouteOptions } from './useRouteOptions';
import { getVisitErrorMessage } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';
import type { VisitReceipt } from '../../types/receipt';
import { createEmptyRouteSelection, formatPriceInput, hasUserRoute } from './visitRules';
import { dateInVisitZone } from './visitTime';

const TRIP_CONFIRM_ID = 'trip-confirm';
const MANUAL_TOGGLE_ID = 'complete-manual';

/** What the confirmation must say about the trip and the parts that were not saved. */
export interface CompletionInfo {
  /** The receipts of the visit, saved after the visit. */
  receipts: VisitReceipt[];
  /** What happened to them, for the confirmation; set when they were saved. */
  receiptNotice: string;
  costsEntered: boolean;
  /** recorded: a trip is sent; off: Kirjaa matka was turned off; no-route: no route was chosen. */
  tripState: 'recorded' | 'off' | 'no-route';
  /** The sent route, for example Kotikäynti · 10,6 km; empty when no trip is sent. */
  tripSummary: string;
  /** routeId|date of an own route whose trip is sent, or empty. */
  ownRouteKey: string;
}

/** kuitti for one receipt, kuitit for more. */
function receiptsWord(receipts: VisitReceipt[]): string {
  if (receipts.length > 1) {
    return 'kuitit';
  }
  return 'kuitti';
}

/** For example: Edellisen käynnin muistiinpano ja kuitti tyhjennettiin. */
function describeCleared(parts: string[]): string {
  if (parts.length === 0) {
    return '';
  }
  let list = parts[0];
  if (parts.length === 2) {
    list = `${parts[0]} ja ${parts[1]}`;
  } else if (parts.length > 2) {
    list = `${parts.slice(0, -1).join(', ')} ja ${parts[parts.length - 1]}`;
  }
  return `Edellisen käynnin ${list} tyhjennettiin.`;
}

/** The completion has its own wording where the general message would mislead. */
function getCompletionErrorMessage(kind: VisitErrorKind): string {
  if (kind === 'unknown-outcome') {
    return 'Merkinnän onnistumista ei voitu varmistaa. Tarkista käynnin tila ennen uutta yritystä.';
  }
  if (kind === 'not-found') {
    return 'Valittua käyntiä ei enää löydy. Käyntilista on päivitetty.';
  }
  if (kind === 'invalid') {
    return 'Palvelu ei hyväksynyt merkintää. Tarkista ajat. Käynti voi olla jo merkitty toteutuneeksi.';
  }
  return getVisitErrorMessage(kind);
}

function toClientNumber(value: string): number | null {
  const number = Number(value);
  if (!value || !Number.isInteger(number) || number < 1) {
    return null;
  }
  return number;
}

function isTripField(id: string): boolean {
  return id === TRIP_CONFIRM_ID || id.startsWith(`${TRIP_PREFIX}-`);
}

interface CompleteVisitFormProps {
  gateway: VisitGateway;
  /**
   * Whether receipts can be added (a receipt gateway exists), and whether their merchant,
   * notes and files can be saved (the server's protection is on).
   */
  receipts?: { protectedFieldsEnabled: boolean } | null;
  options: VisitOptions;
  draft: CompletionDraft;
  saveError: VisitErrorKind | null;
  isSaving: boolean;
  /** routeId|date of own routes whose trip was saved in this session. */
  recordedOwnRoutes: string[];
  places: PlaceMenu;
  onChange: (changes: Partial<CompletionDraft>) => void;
  onSaveErrorChange: (kind: VisitErrorKind | null) => void;
  /** Resolves to the error kind of the completion, or null when it succeeded. */
  onSubmit: (
    visitId: number,
    request: VisitCompletionRequest,
    trip: VisitTripRequest | null,
    info: CompletionInfo,
  ) => Promise<VisitErrorKind | null>;
  onSubmitManual: (
    request: CompletedVisitRequest,
    trip: VisitTripRequest | null,
    info: CompletionInfo,
  ) => Promise<VisitErrorKind | null>;
}

export function CompleteVisitForm({
  gateway,
  receipts = null,
  options,
  draft,
  saveError,
  isSaving,
  recordedOwnRoutes,
  places,
  onChange,
  onSaveErrorChange,
  onSubmit,
  onSubmitManual,
}: CompleteVisitFormProps) {
  const isCompact = useCompactLayout();
  const { visits, errorKind: loadError, reload } = usePlannedVisits(gateway);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [isOptionsOpen, setIsOptionsOpen] = useState(false);
  // Says what was emptied when another visit was chosen.
  const [clearedNotice, setClearedNotice] = useState('');
  // clientId|date of a manual visit that the user was warned about; the next press saves it.
  const [warnedDuplicate, setWarnedDuplicate] = useState('');
  const needsCheck = saveError === 'unknown-outcome';
  const optionsExpanded = isOptionsOpen;
  const manual = draft.manual;
  const manualDraft = draft.manualDraft;

  let loadedVisits: PlannedVisitSummary[] = [];
  if (visits) {
    loadedVisits = visits;
  }
  // The copy kept in the draft, so that its plan is known also while the list reloads.
  const chosenVisit = draft.chosenVisit;

  // Kirjaa matka is on by default: the home visit, or the route chosen at planning, is shown
  // beside it and sent only when the visit is confirmed. Turned off, nothing about travel is sent.
  const tripOn = draft.tripConfirmed;
  let travelClientId: number | null = null;
  let plannedVisitId: number | null = null;
  if (manual) {
    travelClientId = toClientNumber(manualDraft.clientId);
  } else if (chosenVisit) {
    travelClientId = chosenVisit.clientId;
    plannedVisitId = chosenVisit.id;
  }
  const routes = useRouteOptions(gateway, travelClientId, plannedVisitId);
  const route = draft.route;

  // The route chosen at planning, or else the home visit, is chosen first.
  useEffect(() => {
    if (route.origin !== 'none' || !routes.isReady || routes.clientRoutes === null) {
      return;
    }
    const offered = automaticRoute(routes.plannedRoute, routes.clientRoutes, routes.ownRoutes);
    if (offered) {
      onChange({ route: offered });
    } else {
      onChange({ route: { ...route, origin: 'auto' } });
    }
  }, [route, routes.isReady, routes.clientRoutes, routes.ownRoutes, routes.plannedRoute, onChange]);

  // An error disappears as soon as its field is edited. Nothing changes while saving.
  function changeField(changes: Partial<CompletionDraft>, editedIds: string[]) {
    if (isSaving) {
      return;
    }
    const remaining: FieldErrors = { ...errors };
    for (const id of editedIds) {
      delete remaining[id];
    }
    setErrors(remaining);
    onChange(changes);
  }

  function toggleOptions() {
    if (!optionsExpanded) {
      revealPanel('complete-options-panel');
    }
    setIsOptionsOpen(!optionsExpanded);
  }

  /** A new start gives a new default end, unless the user has set the end. */
  function changeStart(changes: { startDate?: string; startTime?: string }, editedId: string) {
    let startDate = draft.startDate;
    if (changes.startDate !== undefined) {
      startDate = changes.startDate;
    }
    let startTime = draft.startTime;
    if (changes.startTime !== undefined) {
      startTime = changes.startTime;
    }
    if (draft.endEdited) {
      changeField({ ...changes, startInstant: '' }, [editedId]);
      return;
    }
    const end = defaultEndWithInstant(chosenVisit, startDate, startTime, options.services, new Date());
    changeField(
      { ...changes, startInstant: '', endDate: end.endDate, endTime: end.endTime, endInstant: end.endInstant },
      [editedId, completionFieldIds.endDate, completionFieldIds.endTime],
    );
  }

  /**
   * Input given for one visit is never sent with another, so choosing a different visit
   * empties the note and the receipt. Input given before any visit was chosen stays. Travel
   * starts over, turned on with the default route, on every change of the visit. Choosing the
   * visit that is already chosen changes nothing.
   */
  function selectVisit(visit: PlannedVisitSummary) {
    if (isSaving || draft.visitId === String(visit.id)) {
      return;
    }
    const changes = prefillFromVisit(visit, options.services, new Date());
    const editedIds = [
      completionFieldIds.visit,
      completionFieldIds.startDate,
      completionFieldIds.startTime,
      completionFieldIds.endDate,
      completionFieldIds.endTime,
    ];
    const cleared: string[] = [];
    if (draft.visitId) {
      if (draft.note.trim()) {
        cleared.push('muistiinpano');
      }
      if (draft.receipts.length > 0) {
        cleared.push(receiptsWord(draft.receipts));
      }
      if (hasUserRoute(route)) {
        cleared.push('ajettu matka');
      }
      changes.note = '';
      changes.receipts = [];
      editedIds.push(completionFieldIds.note);
    }
    // No travel data is carried from one visit to another.
    changes.route = createEmptyRouteSelection();
    changes.tripConfirmed = true;
    for (const id of Object.keys(errors)) {
      if (isTripField(id)) {
        editedIds.push(id);
      }
    }
    setClearedNotice(describeCleared(cleared));
    changeField(changes, editedIds);
  }

  function toggleManual(checked: boolean) {
    if (isSaving) {
      return;
    }
    setErrors({});
    setWarnedDuplicate('');
    // A route belongs to a client, and the client changes with the mode. The receipt of one
    // visit is never sent with another.
    const changes: Partial<CompletionDraft> = {
      manual: checked,
      route: createEmptyRouteSelection(),
      tripConfirmed: true,
      receipts: [],
    };
    // Nor is the note: a note written for the chosen planned visit, or for the visit filled
    // by hand, is emptied. A note written before any visit was chosen stays, as when a visit
    // is chosen. What is emptied is told, as when another visit is chosen.
    const cleared: string[] = [];
    if (draft.manual || draft.visitId) {
      changes.note = '';
      if (draft.note.trim()) {
        cleared.push('muistiinpano');
      }
    }
    if (draft.receipts.length > 0) {
      cleared.push(receiptsWord(draft.receipts));
    }
    if (hasUserRoute(route)) {
      cleared.push('ajettu matka');
    }
    setClearedNotice(describeCleared(cleared));
    onChange(changes);
  }

  /** Every change of the manual visit gives a new default end, unless the user has set it. */
  function changeManual(changes: Partial<ManualCompletionDraft>, editedIds: string[]) {
    const next: ManualCompletionDraft = { ...manualDraft, ...changes };
    const ids = [...editedIds];
    if (!next.endEdited && changes.endTime === undefined) {
      const end = manualDefaultEnd(next, options.services, new Date());
      next.endTime = end.endTime;
      next.endInstant = end.endInstant;
      ids.push(manualFieldIds.endTime);
    }
    const draftChanges: Partial<CompletionDraft> = { manualDraft: next };
    if (changes.clientId !== undefined && changes.clientId !== manualDraft.clientId) {
      draftChanges.route = createEmptyRouteSelection();
      draftChanges.tripConfirmed = true;
      for (const id of Object.keys(errors)) {
        if (isTripField(id)) {
          ids.push(id);
        }
      }
      // Another client is another visit: as when another planned visit is chosen, the note and
      // the receipt given for the previous client are emptied, and the user is told. Input
      // given before any client was chosen stays.
      const cleared: string[] = [];
      if (manualDraft.clientId) {
        if (draft.note.trim()) {
          cleared.push('muistiinpano');
        }
        if (draft.receipts.length > 0) {
          cleared.push(receiptsWord(draft.receipts));
        }
        if (hasUserRoute(route)) {
          cleared.push('ajettu matka');
        }
        draftChanges.note = '';
        draftChanges.receipts = [];
        ids.push(manualFieldIds.note);
      }
      setClearedNotice(describeCleared(cleared));
    }
    changeField(draftChanges, ids);
  }

  function selectManualClient(clientId: string) {
    let client = null;
    for (const option of options.clients) {
      if (String(option.id) === clientId) {
        client = option;
      }
    }
    const defaults = clientDefaults(client, manualDraft, options.services);
    const ids = [manualFieldIds.clientId];
    if (defaults.serviceId !== undefined) {
      ids.push(manualFieldIds.serviceId, manualFieldIds.price);
    }
    changeManual({ clientId, ...defaults }, ids);
  }

  function selectManualService(serviceId: string) {
    let price = '';
    for (const service of options.services) {
      if (String(service.id) === serviceId) {
        price = formatPriceInput(service.defaultHourlyRate);
      }
    }
    changeManual({ serviceId, price }, [manualFieldIds.serviceId, manualFieldIds.price]);
  }

  /** Choosing or editing a route never turns Kirjaa matka on or off; only its own box does. */
  function changeRoute(selection: RouteSelection, editedId: string) {
    if (isSaving) {
      return;
    }
    const remaining = withoutRemovedLegErrors(errors, route.legs, selection.legs, TRIP_PREFIX);
    delete remaining[editedId];
    delete remaining[TRIP_CONFIRM_ID];
    setErrors(remaining);
    onChange({ route: selection });
  }

  /** Turned off, nothing about travel is shown, checked or sent. Turned on, the home visit is chosen. */
  function toggleTrip(checked: boolean) {
    const ids: string[] = [];
    for (const id of Object.keys(errors)) {
      if (isTripField(id)) {
        ids.push(id);
      }
    }
    const changes: Partial<CompletionDraft> = { tripConfirmed: checked };
    if (checked) {
      changes.route = homeVisitRoute();
    }
    changeField(changes, ids);
  }

  /** The home visit of the client, or no route when it is not known; routes still loading choose later. */
  function homeVisitRoute(): RouteSelection {
    const empty = createEmptyRouteSelection();
    if (routes.clientRoutes === null) {
      return empty;
    }
    for (const saved of routes.clientRoutes) {
      if (saved.isDefault) {
        return { ...empty, kind: 'client', routeId: saved.id, origin: 'auto' };
      }
    }
    return { ...empty, origin: 'auto' };
  }

  function legIds(legs: RouteLegDraft[]): string[] {
    const ids: string[] = [TRIP_CONFIRM_ID];
    for (let index = 0; index < route.places.length; index += 1) {
      ids.push(placeFieldId(TRIP_PREFIX, index));
    }
    for (const leg of legs) {
      ids.push(legFieldId(TRIP_PREFIX, leg.key, 'from'));
      ids.push(legFieldId(TRIP_PREFIX, leg.key, 'to'));
      ids.push(legFieldId(TRIP_PREFIX, leg.key, 'distance'));
    }
    return ids;
  }

  function fieldOrder(): string[] {
    let ids = [
      completionFieldIds.visit,
      completionFieldIds.startDate,
      completionFieldIds.startTime,
      completionFieldIds.endDate,
      completionFieldIds.endTime,
    ];
    if (manual) {
      ids = [
        manualFieldIds.clientId,
        manualFieldIds.serviceId,
        manualFieldIds.price,
        manualFieldIds.date,
        manualFieldIds.startTime,
        manualFieldIds.endTime,
      ];
    }
    for (const id of legIds(route.legs)) {
      ids.push(id);
    }
    ids.push(completionFieldIds.note);
    return ids;
  }

  /** Shows the errors and moves the focus to the first of them. */
  function showErrors(found: FieldErrors) {
    setErrors(found);
    focusFirstInvalid(fieldOrder(), found);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (isSaving || needsCheck) {
      return;
    }
    onSaveErrorChange(null);
    setClearedNotice('');

    // The trip is sent as copies of the values shown now. Without a route nothing is sent and
    // nothing blocks the completion; a route the user partly typed is still checked.
    const shownLegs = selectedTripLegs(route, routes.clientRoutes, routes.ownRoutes);
    let sentLegs: RouteLegDraft[] | null = null;
    let tripState: CompletionInfo['tripState'] = 'off';
    let tripSummary = '';
    if (tripOn && shownLegs === null) {
      tripState = 'no-route';
    } else if (tripOn) {
      sentLegs = shownLegs;
      tripState = 'recorded';
      tripSummary = routeDetail(route, routes.clientRoutes, routes.ownRoutes);
    }
    // Every place a manual route shows must be chosen once any of them is.
    let tripPlaceErrors: FieldErrors = {};
    if (tripOn) {
      tripPlaceErrors = placeErrors(route, TRIP_PREFIX);
    }

    let visitDate = draft.startDate;
    if (manual) {
      visitDate = manualDraft.date;
    }
    let ownRouteKey = '';
    const ownRoute = chosenOwnRoute(route, routes.ownRoutes);
    if (sentLegs && ownRoute) {
      ownRouteKey = `${ownRoute.id}|${visitDate}`;
    }
    const info: CompletionInfo = {
      receipts: draft.receipts,
      receiptNotice: '',
      costsEntered: manual && countFilledCosts(manualDraft.costs) > 0,
      tripState,
      tripSummary,
      ownRouteKey,
    };

    // The times are compared with the moment of saving, not of opening the view.
    const now = new Date();
    if (manual) {
      const result = buildManualCompletion(manualDraft, draft.note, options.services, now, sentLegs);
      const found: FieldErrors = { ...result.errors, ...tripPlaceErrors };
      if (route.kind !== 'manual' && Object.keys(found).some(isLegError)) {
        found[TRIP_CONFIRM_ID] = 'Valitun reitin tietoja ei voi tallentaa. Valitse manuaalinen reitti ja korjaa kilometrit.';
      }
      if (!result.request || Object.keys(found).length > 0) {
        showErrors(found);
        return;
      }
      setErrors({});
      // A planned visit of the same client and day may be the one meant, so the first press only warns.
      const duplicateKey = `${manualDraft.clientId}|${manualDraft.date}`;
      if (findSamePlannedVisit(loadedVisits, manualDraft.clientId, manualDraft.date) && warnedDuplicate !== duplicateKey) {
        setWarnedDuplicate(duplicateKey);
        return;
      }
      setWarnedDuplicate('');
      await onSubmitManual(result.request, result.trip, info);
      return;
    }

    const result = buildCompletion(draft, loadedVisits, now, sentLegs);
    const found: FieldErrors = { ...result.errors, ...tripPlaceErrors };
    if (route.kind !== 'manual' && Object.keys(found).some(isLegError)) {
      found[TRIP_CONFIRM_ID] = 'Valitun reitin tietoja ei voi tallentaa. Valitse manuaalinen reitti ja korjaa kilometrit.';
    }
    if (!result.request || result.visitId === null || Object.keys(found).length > 0) {
      showErrors(found);
      return;
    }
    setErrors({});
    const outcome = await onSubmit(result.visitId, result.request, result.trip, info);
    // A visit that is gone is removed from the list.
    if (outcome === 'not-found') {
      reload();
    }
  }

  // The list is loaded again so that a visit completed meanwhile disappears from it.
  function acknowledge() {
    onSaveErrorChange(null);
    reload();
  }

  // Tulos uses the price that belongs to the visit: the price of the planned visit itself,
  // which this view does not change, or the price typed for a visit filled by hand.
  let actualMinutes = calculateActualMinutes(draft);
  let visitPrice: string | null = null;
  if (chosenVisit) {
    visitPrice = chosenVisit.price;
  }
  if (manual) {
    actualMinutes = calculateManualMinutes(manualDraft);
    visitPrice = manualDraft.price;
  }
  const durationText = <VisitSummary minutes={actualMinutes} price={visitPrice} />;

  let visitDate = draft.startDate;
  if (manual) {
    visitDate = manualDraft.date;
  }
  const ownRoute = chosenOwnRoute(route, routes.ownRoutes);
  const routeWarnings: string[] = [];
  if (ownRoute && ownRoute.clientIds && ownRoute.clientIds.length > 1) {
    routeWarnings.push('Reitti kattaa useamman asiakkaan. Kirjaa kilometrit vain yhdelle käynnille.');
  }
  if (ownRoute && recordedOwnRoutes.includes(`${ownRoute.id}|${visitDate}`)) {
    routeWarnings.push('Tämä reitti on jo kirjattu tälle päivälle tämän istunnon aikana. Kirjaa se vain kerran.');
  }

  let area = '';
  for (const client of options.clients) {
    if (client.id === travelClientId && client.travel) {
      area = client.travel.area;
    }
  }

  // Kirjaa matka with the route right below it, in the main form.
  const tripFields = (
    <TripFields
      checkboxId={TRIP_CONFIRM_ID}
      prefix={TRIP_PREFIX}
      checked={tripOn}
      onToggle={toggleTrip}
      routes={routes}
      selection={route}
      errors={errors}
      hasClient={travelClientId !== null}
      clients={options.clients}
      places={places}
      area={area}
      showSaveAsStandard={false}
      onChange={changeRoute}
    >
      {routeWarnings.map((warning) => (
        <StatusBanner key={warning} message={warning} />
      ))}
    </TripFields>
  );

  let saveErrorMessage = null;
  if (saveError) {
    saveErrorMessage = <StatusBanner variant="error" message={getCompletionErrorMessage(saveError)} />;
  }

  let duplicateMessage = null;
  const duplicate = findSamePlannedVisit(loadedVisits, manualDraft.clientId, manualDraft.date);
  if (manual && duplicate && warnedDuplicate === `${manualDraft.clientId}|${manualDraft.date}`) {
    const label = describePlannedVisit(duplicate, options);
    duplicateMessage = (
      <StatusBanner
        message={
          `Asiakkaalla on tälle päivälle suunniteltu käynti (${label.title}, ${label.when}). ` +
          'Merkitse se mieluummin listasta. Jos kyse on eri käynnistä, paina Merkitse toteutuneeksi uudelleen.'
        }
      />
    );
  }

  let acknowledgeButton = null;
  if (needsCheck) {
    acknowledgeButton = (
      <Button variant="secondary" onClick={acknowledge}>
        Olen tarkistanut, yritän uudelleen
      </Button>
    );
  }

  let saveLabel = 'Merkitse toteutuneeksi';
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }

  const now = new Date();
  const today = dateInVisitZone(now);

  let clearedMessage = null;
  if (clearedNotice) {
    clearedMessage = (
      <p className="visit-mode-note" role="status">
        {clearedNotice}
      </p>
    );
  }

  // The end of a visit from an earlier day is left empty when it cannot be counted.
  let endMissingText = '';
  if (!manual && chosenVisit && !draft.endEdited && !draft.endDate && !draft.endTime) {
    const end = defaultEnd(chosenVisit, draft.startDate, draft.startTime, options.services, now, draft.startInstant);
    if (end.source === 'no-duration') {
      endMissingText = 'Käynnin kestoa ei tiedetä. Anna päättymisaika.';
    } else if (end.source === 'planned-future') {
      endMissingText = 'Suunniteltu päättymisaika ei ole vielä mennyt. Anna päättymisaika.';
    }
  }
  let endMissingMessage = null;
  if (endMissingText) {
    endMissingMessage = <p className="visit-mode-note">{endMissingText}</p>;
  }

  const manualToggle = (
    <CheckboxField
      id={MANUAL_TOGGLE_ID}
      label="Täytä manuaalisesti"
      checked={manual}
      className="visit-complete__manual"
      onChange={toggleManual}
    />
  );

  let selection;
  let times;
  if (manual) {
    selection = (
      <FormSection title="Käynnin tiedot" icon={ListChecks} className="visit-complete__visits">
        {manualToggle}
        <ManualVisitFields
          options={options}
          draft={manualDraft}
          maxDate={today}
          errors={errors}
          onClient={selectManualClient}
          onService={selectManualService}
          onPrice={(price) => changeManual({ price }, [manualFieldIds.price])}
          onDate={(date) => changeManual({ date }, [manualFieldIds.date])}
        />
        {clearedMessage}
      </FormSection>
    );
    times = (
      <FormSection title="Työaika" icon={Clock3} className="visit-complete__times visit-manual__times">
        <div className="visit-manual__start">
          <TimeField
            id={manualFieldIds.startTime}
            label="Alkamisaika"
            value={manualDraft.startTime}
            error={errors[manualFieldIds.startTime]}
            onChange={(startTime) => changeManual({ startTime }, [manualFieldIds.startTime])}
          />
        </div>
        <div className="visit-manual__end">
          <TimeField
            id={manualFieldIds.endTime}
            label="Päättymisaika"
            value={manualDraft.endTime}
            error={errors[manualFieldIds.endTime]}
            onChange={(endTime) =>
              changeManual({ endTime, endEdited: true, endInstant: '' }, [manualFieldIds.endTime])
            }
          />
        </div>
        {durationText}
      </FormSection>
    );
  } else {
    const picker = (
      <PlannedVisitPicker
        isCompact={isCompact}
        visits={visits}
        loadError={loadError}
        options={options}
        selectedId={draft.visitId}
        error={errors[completionFieldIds.visit]}
        onRetry={reload}
        onSelect={selectVisit}
      />
    );
    let choices = (
      <>
        {manualToggle}
        {picker}
      </>
    );
    if (isCompact) {
      choices = (
        <div className="visit-complete__pick-row">
          {picker}
          {manualToggle}
        </div>
      );
    }
    selection = (
      <FormSection title="Valitse käynti" icon={ListChecks} className="visit-complete__visits">
        {choices}
        {clearedMessage}
      </FormSection>
    );
    times = (
      <FormSection title="Työaika" icon={Clock3} className="visit-complete__times">
        <MomentFields
          id={completionFieldIds.startTime}
          dateLabel="Alkamispäivä"
          timeLabel="Alkamisaika"
          date={draft.startDate}
          time={draft.startTime}
          maxDate={today}
          dateError={errors[completionFieldIds.startDate]}
          timeError={errors[completionFieldIds.startTime]}
          onDate={(startDate) => changeStart({ startDate }, completionFieldIds.startDate)}
          onTime={(startTime) => changeStart({ startTime }, completionFieldIds.startTime)}
        />
        <MomentFields
          id={completionFieldIds.endTime}
          dateLabel="Päättymispäivä"
          timeLabel="Päättymisaika"
          date={draft.endDate}
          time={draft.endTime}
          maxDate={today}
          dateError={errors[completionFieldIds.endDate]}
          timeError={errors[completionFieldIds.endTime]}
          onDate={(endDate) => changeField({ endDate, endEdited: true, endInstant: '' }, [completionFieldIds.endDate])}
          onTime={(endTime) => changeField({ endTime, endEdited: true, endInstant: '' }, [completionFieldIds.endTime])}
        />
        {endMissingMessage}
        {durationText}
      </FormSection>
    );
  }

  // Both flows have the receipt; a visit entered by hand has its extra costs too.
  let costs = null;
  if (manual) {
    costs = (
      <ExtraCostsEditor
        costs={manualDraft.costs}
        onChange={(changedCosts) => changeField({ manualDraft: { ...manualDraft, costs: changedCosts } }, [])}
      />
    );
  }

  // The same frame as quick entry: two columns on a wide screen, then the note and the button.
  // The fieldset locks every field while a save is in progress.
  return (
    <form className="visit-form visit-complete" onSubmit={handleSubmit} noValidate aria-label="Merkitse toteutuneeksi">
      <fieldset className="visit-form__lock" disabled={isSaving}>
        <legend className="sr-only">Käynnin tiedot</legend>
        <FormGrid columns={2} className="visit-form__selection">
          {selection}

          <div className="visit-complete__side">
            {times}

            {tripFields}

            <div className="visit-complete__options">
              <DisclosureButton
                id="complete-options-toggle"
                controls="complete-options-panel"
                label="Lisävalinnat"
                icon={Settings}
                isExpanded={optionsExpanded}
                onToggle={toggleOptions}
              />
              <div id="complete-options-panel" className="visit-options" hidden={!optionsExpanded}>
                {receipts ? (
                  <VisitReceiptsSection
                    key={`${String(manual)}-${draft.visitId}`}
                    protectedFieldsEnabled={receipts.protectedFieldsEnabled}
                    receipts={draft.receipts}
                    disabled={isSaving}
                    onChange={(changedReceipts) => changeField({ receipts: changedReceipts }, [])}
                  />
                ) : null}
                {costs}
              </div>
            </div>
          </div>
        </FormGrid>

        <FormSection title="Muistiinpanot" icon={MessageSquare} className="form-section--note">
          <NoteField
            value={draft.note}
            error={errors[completionFieldIds.note]}
            onChange={(note) => changeField({ note }, [completionFieldIds.note])}
          />
        </FormSection>
      </fieldset>
      {saveErrorMessage}
      {duplicateMessage}
      <ActionBar>
        {acknowledgeButton}
        <Button type="submit" icon={CircleCheck} className="visit-form__save" disabled={isSaving || needsCheck}>
          {saveLabel}
        </Button>
      </ActionBar>
    </form>
  );
}

function isLegError(id: string): boolean {
  return id.startsWith(`${TRIP_PREFIX}-`);
}
