import { useCallback, useEffect, useRef, useState } from 'react';
import { CalendarPlus } from 'lucide-react';
import { useLocation, useNavigate, useOutletContext, useSearchParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { LilyDecoration } from '../../components/LilyDecoration';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import type { LayoutOutletContext } from '../../types/navigation';
import type { VisitCalendarGateway } from '../calendar/calendarGateway';
import { calendarReturnPath } from '../calendar/calendarState';
import type {
  CompletedVisitRequest,
  CompletionDraft,
  PlanExtras,
  PlannedRoute,
  PlannedVisitRequest,
  RouteLegDraft,
  VisitCompletionRequest,
  VisitDraft,
  VisitMode,
  VisitTripRequest,
} from '../../types/visit';
import {
  completedChanges,
  draftFromVisit,
  extrasFromVisit,
  manualDraftFromVisit,
  plannedChanges,
  readFormRequest,
  toPlannedSummary,
} from './calendarPrefill';
import type { FormRequest } from './calendarPrefill';
import { CompleteVisitForm } from './CompleteVisitForm';
import type { CompletionInfo } from './CompleteVisitForm';
import { DetailedEntryForm } from './DetailedEntryForm';
import { ModeSelector } from './components/ModeSelector';
import { SaveConfirmation } from './components/SaveConfirmation';
import { createEmptyCompletionDraft, prefillFromVisit } from './completionRules';
import { QuickEntryForm } from './QuickEntryForm';
import { requestToLegDrafts } from './routeRules';
import { TripRetryPanel } from './TripRetryPanel';
import type { ReceiptGateway } from '../receipts/receiptGateway';
import { saveVisitReceipts } from '../receipts/receiptSaving';
import { usePlaces } from './usePlaces';
import { useVisitOptions } from './useVisitOptions';
import { errorKindOf, getVisitErrorMessage } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';
import {
  NORMAL_PRIORITY,
  createEmptyDraft,
  createEmptyPlanExtras,
  createEmptyRouteSelection,
  hasDetailedExtras,
  hasUserRoute,
} from './visitRules';

interface Confirmation {
  title: string;
  notices: string[];
  actionLabel?: string;
}

/**
 * The visit was completed, but its driven trip still has to be saved. The rows are a copy
 * of the trip that was sent, so nothing done in the form afterwards can change them.
 */
interface PendingTrip {
  visitId: number;
  error: VisitErrorKind;
  legs: RouteLegDraft[];
  info: CompletionInfo;
}

/** Names the details of the detailed view that a quick entry save would leave out. */
function describeUnsavedExtras(extras: PlanExtras): string {
  const parts: string[] = [];
  if (extras.priority !== NORMAL_PRIORITY) {
    parts.push('kiireellisyys');
  }
  if (extras.description.trim()) {
    parts.push('työn kuvaus');
  }
  if (extras.tripOn && hasUserRoute(extras.route)) {
    parts.push('reitti');
  }
  let list = parts.join(', ');
  if (parts.length > 1) {
    list = `${parts.slice(0, -1).join(', ')} ja ${parts[parts.length - 1]}`;
  }
  return (
    `Laajanäkymän tiedot (${list}) eivät tallennu pikamerkinnässä. ` +
    'Tallenna ilman niitä painamalla Tallenna käynti uudelleen, tai siirry Laajanäkymään.'
  );
}

interface VisitPageProps {
  gateway: VisitGateway;
  /** Lets the calendar open a visit for editing, copying or completing. */
  calendarGateway?: VisitCalendarGateway;
  /** Kuittivarasto: receipts added in the completion are saved, linked to the visit. */
  receiptGateway?: ReceiptGateway;
}

/** The visit being edited: a plan in the detailed view, or completed details in the completion. */
interface EditTarget {
  id: number;
  kind: 'planned' | 'completed';
}

function initialMode(request: FormRequest): VisitMode {
  if (request.mode) {
    return request.mode;
  }
  return 'quick';
}

/** A day chosen in the calendar starts a new plan on that day. */
function initialDraft(request: FormRequest): VisitDraft {
  const draft = createEmptyDraft();
  if (request.date && request.mode === 'detailed') {
    draft.dateChoice = 'other';
    draft.otherDate = request.date;
  }
  return draft;
}

/** A past day chosen in the calendar starts a visit entered by hand on that day. */
function initialCompletion(request: FormRequest): CompletionDraft {
  const completion = createEmptyCompletionDraft(new Date());
  if (request.date && request.mode === 'complete') {
    completion.manual = true;
    completion.manualDraft = { ...completion.manualDraft, date: request.date };
  }
  return completion;
}

/** Another address of the view, for example a visit opened from the calendar, starts the view anew. */
export function VisitPage(props: VisitPageProps) {
  const location = useLocation();
  return <VisitPageContent key={location.search} {...props} />;
}

function VisitPageContent({ gateway, calendarGateway, receiptGateway }: VisitPageProps) {
  const { notify } = useOutletContext<LayoutOutletContext>();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [request] = useState<FormRequest>(() => readFormRequest(searchParams));
  const { options, errorKind, reload } = useVisitOptions(gateway);
  const [mode, setMode] = useState<VisitMode>(() => initialMode(request));
  // The drafts live here, in memory only, so that they survive a change of mode.
  const [draft, setDraft] = useState<VisitDraft>(() => initialDraft(request));
  const [extras, setExtras] = useState<PlanExtras>(createEmptyPlanExtras);
  const [completion, setCompletion] = useState<CompletionDraft>(() => initialCompletion(request));
  const [editTarget, setEditTarget] = useState<EditTarget | null>(null);
  // A visit named by the calendar is loaded before the form is shown.
  const [isPrefilling, setIsPrefilling] = useState(
    calendarGateway !== undefined &&
      (request.editId !== null || request.copyId !== null || request.completeId !== null),
  );
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null);
  // Saving is tracked here, so that a save in progress cannot be left for another mode.
  const [isSaving, setIsSaving] = useState(false);
  // A ref blocks a second save before the disabled button has been rendered.
  const isSavingRef = useRef(false);
  // Quick entry and the detailed view share one plan, so an uncertain save locks both.
  const [planError, setPlanError] = useState<VisitErrorKind | null>(null);
  const [completionError, setCompletionError] = useState<VisitErrorKind | null>(null);
  const [pendingTrip, setPendingTrip] = useState<PendingTrip | null>(null);
  // Set when quick entry was asked to save while details of the detailed view exist.
  const [quickNotice, setQuickNotice] = useState('');
  // routeId|date of the own routes whose trip was saved while the page is open. Memory only.
  const [recordedOwnRoutes, setRecordedOwnRoutes] = useState<string[]>([]);
  // Errand places named in the route menus, shared by the detailed view and the completion.
  const places = usePlaces(gateway);

  // Fills the form from the visit the calendar named, once the clients and services are known.
  useEffect(() => {
    if (!isPrefilling || !options || !calendarGateway) {
      return undefined;
    }
    let isCurrent = true;
    const services = options.services;

    async function prefill(source: VisitCalendarGateway) {
      let wantedId = request.editId;
      if (wantedId === null) {
        wantedId = request.copyId;
      }
      if (wantedId === null) {
        wantedId = request.completeId;
      }
      let found = null;
      try {
        if (wantedId !== null) {
          found = await source.loadVisit(wantedId);
        }
      } catch {
        found = null;
      }
      if (!isCurrent) {
        return;
      }
      const now = new Date();
      if (!found) {
        notify('Valittua käyntiä ei löytynyt.');
      } else if (request.editId !== null && !source.updateVisit) {
        // The data source cannot save the change, so the form is not opened for editing.
        notify('Käyntiä ei voi vielä muokata.');
      } else if (request.editId !== null && found.status === 'completed') {
        // Kirjaa matka starts off, so that the recorded kilometres stay unless a route is chosen.
        setCompletion({
          ...createEmptyCompletionDraft(now),
          manual: true,
          manualDraft: manualDraftFromVisit(found, now),
          note: found.note || '',
          tripConfirmed: false,
        });
        setMode('complete');
        setEditTarget({ id: found.id, kind: 'completed' });
      } else if (request.editId !== null && found.status === 'planned') {
        setDraft(draftFromVisit(found, true));
        setExtras({ ...createEmptyPlanExtras(), ...extrasFromVisit(found) });
        setMode('detailed');
        setEditTarget({ id: found.id, kind: 'planned' });
      } else if (request.copyId !== null) {
        setDraft(draftFromVisit(found, false));
        setExtras({ ...createEmptyPlanExtras(), ...extrasFromVisit(found) });
        setMode('detailed');
      } else if (request.completeId !== null && found.status === 'planned') {
        const summary = toPlannedSummary(found);
        setCompletion({ ...createEmptyCompletionDraft(now), ...prefillFromVisit(summary, services, now) });
        setMode('complete');
      } else {
        notify('Käyntiä ei voi enää muuttaa tässä tilassa.');
      }
      setIsPrefilling(false);
    }

    prefill(calendarGateway);
    return () => {
      isCurrent = false;
    };
  }, [isPrefilling, options, calendarGateway, request, notify]);

  /** Back to the calendar it was opened from, with what happened as the layout's message. */
  function returnToCalendar(title: string, notices: string[]): boolean {
    if (request.returnTo === null) {
      return false;
    }
    const parts = [`${title}.`];
    for (const notice of notices) {
      parts.push(notice);
    }
    if (gateway.isPreview) {
      parts.push('Kehitysesikatselu: tietoja ei tallennettu palvelimelle.');
    }
    notify(parts.join(' '));
    navigate(calendarReturnPath(request.returnTo));
    return true;
  }

  function changeDraft(changes: Partial<VisitDraft>) {
    // The routes belong to the client, so another client starts the route over.
    if (changes.clientId !== undefined && changes.clientId !== draft.clientId) {
      setExtras((current) => ({ ...current, route: createEmptyRouteSelection() }));
    }
    setDraft((current) => ({ ...current, ...changes }));
  }

  const changeExtras = useCallback((changes: Partial<PlanExtras>) => {
    setExtras((current) => ({ ...current, ...changes }));
  }, []);

  const changeCompletion = useCallback((changes: Partial<CompletionDraft>) => {
    setCompletion((current) => ({ ...current, ...changes }));
  }, []);

  function changeTripLegs(legs: RouteLegDraft[]) {
    if (pendingTrip) {
      setPendingTrip({ ...pendingTrip, legs });
    }
  }

  function selectMode(nextMode: VisitMode) {
    if (isSavingRef.current) {
      return;
    }
    notify('');
    // A finished save leaves nothing to save again: the drafts were emptied already.
    setConfirmation(null);
    // The details may change in another mode, so quick entry tells about them again.
    setQuickNotice('');
    setMode(nextMode);
  }

  function startSaving(): boolean {
    if (isSavingRef.current) {
      return false;
    }
    isSavingRef.current = true;
    setIsSaving(true);
    return true;
  }

  function stopSaving() {
    isSavingRef.current = false;
    setIsSaving(false);
  }

  async function savePlan(request: PlannedVisitRequest, notices: string[], route: PlannedRoute | null) {
    if (planError === 'unknown-outcome' || !startSaving()) {
      return;
    }
    setPlanError(null);
    try {
      let visitId = 0;
      const updateVisit = calendarGateway?.updateVisit;
      if (editTarget && editTarget.kind === 'planned' && updateVisit) {
        await updateVisit(editTarget.id, plannedChanges(request));
        visitId = editTarget.id;
      } else {
        const created = await gateway.createPlannedVisit(request);
        visitId = created.id;
      }
      if (route) {
        let remembered = false;
        try {
          remembered = await gateway.rememberPlannedRoute(visitId, route);
        } catch {
          remembered = false;
        }
        if (remembered) {
          notices.push('Esikatselu ehdottaa valittua reittiä, kun käynti merkitään toteutuneeksi.');
        } else {
          notices.push('Reittiä ei tallennettu, koska reittien tallennus suunnitelmaan ei ole vielä käytössä.');
        }
      }
      if (returnToCalendar('Käynti tallennettu', notices)) {
        return;
      }
      setDraft(createEmptyDraft());
      setExtras(createEmptyPlanExtras());
      setQuickNotice('');
      setConfirmation({ title: 'Käynti tallennettu', notices });
    } catch (error) {
      setPlanError(errorKindOf(error));
    } finally {
      stopSaving();
    }
  }

  /**
   * Quick entry never sends the details of the detailed view. When some were given, the
   * first press only says so; a second press saves the visit without them.
   */
  function saveQuickPlan(request: PlannedVisitRequest) {
    if (hasDetailedExtras(extras) && !quickNotice) {
      setQuickNotice(describeUnsavedExtras(extras));
      return;
    }
    savePlan(request, [], null);
  }

  /** The route has no backend storage; the preview keeps it in memory for the completion. */
  function saveDetailedPlan(request: PlannedVisitRequest, route: PlannedRoute | null) {
    savePlan(request, [], route);
  }

  /** The confirmation always says whether a trip was recorded. */
  function finishCompletion(tripSaved: boolean, tripSkipped: boolean, info: CompletionInfo) {
    const notices: string[] = [];
    if (tripSaved) {
      notices.push(`Matka kirjattiin: ${info.tripSummary}.`);
    } else if (tripSkipped) {
      notices.push('Ajettua matkaa ei tallennettu.');
    } else if (info.tripState === 'no-route') {
      notices.push('Matkaa ei kirjattu, koska reittiä ei ollut valittuna.');
    } else {
      notices.push('Matkaa ei kirjattu.');
    }
    if (info.receiptNotice) {
      notices.push(info.receiptNotice);
    }
    if (info.costsEntered) {
      notices.push('Lisäkuluja ei tallennettu, koska lisäkulujen tallennus ei ole vielä käytössä.');
    }
    if (tripSaved && info.ownRouteKey) {
      setRecordedOwnRoutes((current) => [...current, info.ownRouteKey]);
    }
    let title = 'Käynti merkitty toteutuneeksi';
    if (editTarget && editTarget.kind === 'completed') {
      title = 'Käynnin tiedot tallennettu';
    }
    if (returnToCalendar(title, notices)) {
      return;
    }
    setCompletion(createEmptyCompletionDraft(new Date()));
    setPendingTrip(null);
    setConfirmation({ title: 'Käynti merkitty toteutuneeksi', notices, actionLabel: 'Merkitse toinen käynti' });
  }

  /**
   * Two separate requests: the visit first, then the trip. If only the trip fails, the
   * visit stays completed and only a copy of the trip can be sent again.
   */
  async function submitCompletion(
    send: () => Promise<number>,
    trip: VisitTripRequest | null,
    info: CompletionInfo,
  ): Promise<VisitErrorKind | null> {
    if (completionError === 'unknown-outcome' || pendingTrip || !startSaving()) {
      return null;
    }
    setCompletionError(null);
    try {
      let visitId = 0;
      try {
        visitId = await send();
      } catch (error) {
        const kind = errorKindOf(error);
        setCompletionError(kind);
        return kind;
      }
      // The visit is saved: its receipts follow, linked to it. A receipt never undoes the
      // visit; what happened to them is told in the confirmation.
      let savedInfo = info;
      if (receiptGateway && info.receipts.length > 0) {
        const receiptNotice = await saveVisitReceipts(receiptGateway, visitId, info.receipts);
        savedInfo = { ...info, receiptNotice };
      }
      if (trip) {
        try {
          await gateway.saveVisitTrip(visitId, trip);
        } catch (error) {
          setPendingTrip({ visitId, error: errorKindOf(error), legs: requestToLegDrafts(trip), info: savedInfo });
          return null;
        }
      }
      finishCompletion(trip !== null, false, savedInfo);
      return null;
    } finally {
      stopSaving();
    }
  }

  function saveCompletion(
    visitId: number,
    request: VisitCompletionRequest,
    trip: VisitTripRequest | null,
    info: CompletionInfo,
  ): Promise<VisitErrorKind | null> {
    return submitCompletion(
      async () => {
        await gateway.completeVisit(visitId, request);
        return visitId;
      },
      trip,
      info,
    );
  }

  function saveManualCompletion(
    request: CompletedVisitRequest,
    trip: VisitTripRequest | null,
    info: CompletionInfo,
  ): Promise<VisitErrorKind | null> {
    return submitCompletion(
      async () => {
        const updateVisit = calendarGateway?.updateVisit;
        if (editTarget && editTarget.kind === 'completed' && updateVisit) {
          await updateVisit(editTarget.id, completedChanges(request));
          return editTarget.id;
        }
        const created = await gateway.createCompletedVisit(request);
        return created.id;
      },
      trip,
      info,
    );
  }

  async function retryTrip(trip: VisitTripRequest) {
    if (!pendingTrip || !startSaving()) {
      return;
    }
    try {
      await gateway.saveVisitTrip(pendingTrip.visitId, trip);
      finishCompletion(true, false, pendingTrip.info);
    } catch (error) {
      setPendingTrip({ ...pendingTrip, error: errorKindOf(error) });
    } finally {
      stopSaving();
    }
  }

  function skipTrip() {
    if (!pendingTrip || isSavingRef.current) {
      return;
    }
    finishCompletion(false, true, pendingTrip.info);
  }

  function startNewVisit() {
    setConfirmation(null);
  }

  let content;
  if (errorKind) {
    content = (
      <div className="visit-load-error">
        <StatusBanner variant="error" message={getVisitErrorMessage(errorKind)} />
        <Button variant="secondary" onClick={reload}>
          Yritä uudelleen
        </Button>
      </div>
    );
  } else if (!options || isPrefilling) {
    content = <StatusBanner variant="loading" message="Ladataan tietoja…" />;
  } else if (confirmation) {
    content = (
      <SaveConfirmation
        title={confirmation.title}
        isPreview={gateway.isPreview}
        notices={confirmation.notices}
        actionLabel={confirmation.actionLabel}
        onNew={startNewVisit}
      />
    );
  } else if (mode === 'detailed') {
    content = (
      <DetailedEntryForm
        gateway={gateway}
        options={options}
        draft={draft}
        extras={extras}
        saveError={planError}
        isSaving={isSaving}
        onChange={changeDraft}
        onExtrasChange={changeExtras}
        onSaveErrorChange={setPlanError}
        onSave={saveDetailedPlan}
        places={places}
      />
    );
  } else if (mode === 'complete' && pendingTrip) {
    content = (
      <TripRetryPanel
        legs={pendingTrip.legs}
        error={pendingTrip.error}
        isSaving={isSaving}
        onLegsChange={changeTripLegs}
        onRetry={retryTrip}
        onSkip={skipTrip}
      />
    );
  } else if (mode === 'complete') {
    content = (
      <CompleteVisitForm
        gateway={gateway}
        receipts={receiptGateway ? { protectedFieldsEnabled: receiptGateway.protectedFieldsEnabled } : null}
        options={options}
        draft={completion}
        saveError={completionError}
        isSaving={isSaving}
        recordedOwnRoutes={recordedOwnRoutes}
        places={places}
        onChange={changeCompletion}
        onSaveErrorChange={setCompletionError}
        onSubmit={saveCompletion}
        onSubmitManual={saveManualCompletion}
      />
    );
  } else {
    content = (
      <QuickEntryForm
        options={options}
        draft={draft}
        saveError={planError}
        isSaving={isSaving}
        onChange={changeDraft}
        onSaveErrorChange={setPlanError}
        onSave={saveQuickPlan}
        notice={quickNotice}
      />
    );
  }

  // An edit keeps its form: another mode would save a new visit instead.
  let pageTitle = 'Luo käynti';
  let modeSelector = null;
  if (editTarget) {
    pageTitle = 'Muokkaa käyntiä';
  } else {
    modeSelector = <ModeSelector active={mode} onSelect={selectMode} />;
  }

  return (
    <PageContainer header={<PageHeader title={pageTitle} icon={CalendarPlus} />}>
      <div className="visit-page">
        {modeSelector}
        <Card as="div" padded className="visit-card">
          {content}
        </Card>
        <div className="visit-page__decorations" aria-hidden="true">
          <LilyDecoration variant="mobile-bottom-left" className="visit-page__lily visit-page__lily--left" />
          <LilyDecoration variant="mobile-bottom-right" className="visit-page__lily visit-page__lily--right" />
        </div>
      </div>
    </PageContainer>
  );
}
