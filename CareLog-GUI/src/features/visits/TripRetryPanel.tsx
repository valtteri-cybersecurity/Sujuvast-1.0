import { useState } from 'react';
import type { FormEvent } from 'react';
import { RotateCcw } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { StatusBanner } from '../../components/StatusBanner';
import type { FieldErrors, RouteLegDraft, VisitTripRequest } from '../../types/visit';
import { RouteLegsEditor } from './components/RouteLegsEditor';
import { buildTrip, legFieldId, withoutRemovedLegErrors } from './completionRules';
import { focusFirstInvalid } from './formFocus';
import { getVisitErrorMessage } from './visitGateway';
import type { VisitErrorKind } from './visitGateway';

const TRIP_PREFIX = 'trip-leg';

function tripErrorMessage(kind: VisitErrorKind): string {
  if (kind === 'unknown-outcome') {
    // Saving the trip replaces the earlier legs, so a repeat cannot save them twice.
    return 'Matkan tallennusta ei voitu varmistaa. Uusi yritys on turvallinen.';
  }
  if (kind === 'not-found') {
    return 'Käyntiä ei löytynyt, joten matkaa ei voitu tallentaa.';
  }
  return getVisitErrorMessage(kind);
}

interface TripRetryPanelProps {
  legs: RouteLegDraft[];
  error: VisitErrorKind;
  isSaving: boolean;
  onLegsChange: (legs: RouteLegDraft[]) => void;
  onRetry: (trip: VisitTripRequest) => void;
  onSkip: () => void;
}

/**
 * Shown when the visit was completed but its trip was not saved. Only the trip can be
 * sent again here; the completion itself is never repeated.
 */
export function TripRetryPanel({ legs, error, isSaving, onLegsChange, onRetry, onSkip }: TripRetryPanelProps) {
  const [errors, setErrors] = useState<FieldErrors>({});
  const [missingLegs, setMissingLegs] = useState(false);

  function changeLegs(changed: RouteLegDraft[], editedId: string) {
    // A removed leg takes its errors with it.
    const remaining = withoutRemovedLegErrors(errors, legs, changed, TRIP_PREFIX);
    delete remaining[editedId];
    setErrors(remaining);
    setMissingLegs(false);
    onLegsChange(changed);
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const result = buildTrip(legs, TRIP_PREFIX);
    setErrors(result.errors);
    if (Object.keys(result.errors).length > 0) {
      const ids: string[] = [];
      for (const leg of legs) {
        ids.push(legFieldId(TRIP_PREFIX, leg.key, 'from'));
        ids.push(legFieldId(TRIP_PREFIX, leg.key, 'to'));
        ids.push(legFieldId(TRIP_PREFIX, leg.key, 'distance'));
      }
      focusFirstInvalid(ids, result.errors);
      return;
    }
    if (!result.request) {
      setMissingLegs(true);
      return;
    }
    onRetry(result.request);
  }

  let missingMessage = null;
  if (missingLegs) {
    missingMessage = (
      <p className="form-field__error" role="alert">
        Lisää vähintään yksi matkaosuus tai jatka tallentamatta matkaa.
      </p>
    );
  }

  let retryLabel = 'Yritä tallentaa matka uudelleen';
  if (isSaving) {
    retryLabel = 'Tallennetaan…';
  }

  return (
    <form className="visit-form visit-trip-retry" onSubmit={handleSubmit} noValidate aria-label="Ajetun matkan tallennus">
      <StatusBanner
        variant="error"
        message={`Käynti on merkitty toteutuneeksi, mutta ajettua matkaa ei tallennettu. ${tripErrorMessage(error)}`}
      />
      <div className="visit-trip">
        <h2 className="visit-subheading">Ajettu matka</h2>
        <RouteLegsEditor
          prefix={TRIP_PREFIX}
          legs={legs}
          errors={errors}
          withDistance
          rowName="Osuus"
          addLabel="Lisää matkaosuus"
          onChange={changeLegs}
        />
      </div>
      {missingMessage}
      <ActionBar>
        <Button variant="secondary" onClick={onSkip} disabled={isSaving}>
          Jatka tallentamatta matkaa
        </Button>
        <Button type="submit" icon={RotateCcw} className="visit-form__save" disabled={isSaving}>
          {retryLabel}
        </Button>
      </ActionBar>
    </form>
  );
}
