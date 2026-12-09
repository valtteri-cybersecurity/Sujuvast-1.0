import { useCallback, useRef, useState } from 'react';
import { CalendarPlus } from 'lucide-react';
import { useOutletContext } from 'react-router-dom';
import { GoldSwoop } from '../../assets/decorations/GoldSwoop';
import { Button } from '../../components/Button';
import { LilyDecoration } from '../../components/LilyDecoration';
import { StatusBanner } from '../../components/StatusBanner';
import type { LayoutOutletContext } from '../../types/navigation';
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
import { CompleteVisitForm } from './CompleteVisitForm';
import type { CompletionInfo } from './CompleteVisitForm';
import { DetailedEntryForm } from './DetailedEntryForm';
import { ModeSelector } from './components/ModeSelector';
import { SaveConfirmation } from './components/SaveConfirmation';
import { createEmptyCompletionDraft } from './completionRules';
import { QuickEntryForm } from './QuickEntryForm';
import { requestToLegDrafts } from './routeRules';
import { TripRetryPanel } from './TripRetryPanel';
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
}

export function VisitPage({ gateway }: VisitPageProps) {
  const { notify } = useOutletContext<LayoutOutletContext>();
  const { options, errorKind, reload } = useVisitOptions(gateway);
  const [mode, setMode] = useState<VisitMode>('quick');
  // The drafts live here, in memory only, so that they survive a change of mode.
  const [draft, setDraft] = useState<VisitDraft>(createEmptyDraft);
  const [extras, setExtras] = useState<PlanExtras>(createEmptyPlanExtras);
  const [completion, setCompletion] = useState<CompletionDraft>(() => createEmptyCompletionDraft(new Date()));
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
      const created = await gateway.createPlannedVisit(request);
      if (route) {
        let remembered = false;
        try {
          remembered = await gateway.rememberPlannedRoute(created.id, route);
        } catch {
          remembered = false;
        }
        if (remembered) {
          notices.push('Esikatselu ehdottaa valittua reittiä, kun käynti merkitään toteutuneeksi.');
        } else {
          notices.push('Reittiä ei tallennettu, koska reittien tallennus suunnitelmaan ei ole vielä käytössä.');
        }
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
    if (info.receiptChosen) {
      notices.push('Kuittia ei tallennettu, koska kuittien tallennus ei ole vielä käytössä.');
    }
    if (info.costsEntered) {
      notices.push('Lisäkuluja ei tallennettu, koska lisäkulujen tallennus ei ole vielä käytössä.');
    }
    if (tripSaved && info.ownRouteKey) {
      setRecordedOwnRoutes((current) => [...current, info.ownRouteKey]);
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
      if (trip) {
        try {
          await gateway.saveVisitTrip(visitId, trip);
        } catch (error) {
          setPendingTrip({ visitId, error: errorKindOf(error), legs: requestToLegDrafts(trip), info });
          return null;
        }
      }
      finishCompletion(trip !== null, false, info);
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
  } else if (!options) {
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

  return (
    <div className="visit-page">
      <div className="visit-heading">
        <CalendarPlus aria-hidden="true" />
        <div>
          <h1>Luo käynti</h1>
          <GoldSwoop className="visit-heading__swoop" />
        </div>
      </div>
      <ModeSelector active={mode} onSelect={selectMode} />
      <div className="visit-card">{content}</div>
      <div className="visit-page__decorations" aria-hidden="true">
        <LilyDecoration variant="mobile-bottom-left" className="visit-page__lily visit-page__lily--left" />
        <LilyDecoration variant="mobile-bottom-right" className="visit-page__lily visit-page__lily--right" />
      </div>
    </div>
  );
}
