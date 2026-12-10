import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { CalendarDays, CircleCheck, Clock3, Euro, Layers3, MessageSquare, UserRound } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormGrid } from '../../components/FormGrid';
import { FormSection } from '../../components/FormSection';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type { PlannedVisitRequest, VisitDraft, VisitErrors, VisitOptions } from '../../types/visit';
import { DateSelector } from './components/DateSelector';
import { NoteField } from './components/NoteField';
import { PriceField } from './components/PriceField';
import { SelectField } from './components/SelectField';
import { TimePairField } from './components/TimePairField';
import { getVisitErrorMessage } from './visitGateway';
import type { VisitErrorKind } from './visitGateway';
import { buildPlannedVisit, formatPriceInput } from './visitRules';

const fieldIds = {
  clientId: 'visit-client',
  serviceId: 'visit-service',
  price: 'visit-price',
  otherDate: 'visit-date',
  startTime: 'visit-start',
  endTime: 'visit-end',
  note: 'visit-note',
};

// A time input inside a closed drop-down is hidden, so its field button takes the focus.
function focusField(id: string) {
  let field = document.getElementById(id);
  if (field?.closest('[hidden]')) {
    field = document.getElementById(`${id}-toggle`);
  }
  field?.focus();
}

interface QuickEntryFormProps {
  options: VisitOptions;
  draft: VisitDraft;
  /** The save state is kept by the page, so that changing the mode cannot bypass it. */
  saveError: VisitErrorKind | null;
  isSaving: boolean;
  onChange: (changes: Partial<VisitDraft>) => void;
  onSaveErrorChange: (kind: VisitErrorKind | null) => void;
  onSave: (request: PlannedVisitRequest) => void;
  /** A message about the save, shown above the button; none in the usual case. */
  notice?: string;
}

export function QuickEntryForm({
  options,
  draft,
  saveError,
  isSaving,
  onChange,
  onSaveErrorChange,
  onSave,
  notice = '',
}: QuickEntryFormProps) {
  const isCompact = useCompactLayout();
  const [errors, setErrors] = useState<VisitErrors>({});
  const needsCheck = saveError === 'unknown-outcome';
  const actionsRef = useRef<HTMLDivElement>(null);

  // A message above the button can push it below the screen, so the button is brought back into view.
  useEffect(() => {
    const actions = actionsRef.current;
    if ((notice || saveError) && actions && typeof actions.scrollIntoView === 'function') {
      actions.scrollIntoView({ block: 'nearest' });
    }
  }, [notice, saveError]);

  // An error disappears as soon as its field is edited.
  function changeField(changes: Partial<VisitDraft>) {
    const remaining: Record<string, string | undefined> = { ...errors };
    for (const field of Object.keys(changes)) {
      delete remaining[field];
    }
    setErrors(remaining);
    onChange(changes);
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

    const result = buildPlannedVisit(draft, options.services, new Date());
    setErrors(result.errors);
    if (!result.request) {
      for (const [field, id] of Object.entries(fieldIds)) {
        if (field in result.errors) {
          // Wait for the field to be shown, for example a closed time panel.
          window.setTimeout(() => focusField(id), 0);
          break;
        }
      }
      return;
    }

    onSave(result.request);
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

  let saveErrorMessage = null;
  if (saveError) {
    saveErrorMessage = <StatusBanner variant="error" message={getVisitErrorMessage(saveError)} />;
  } else if (notice) {
    saveErrorMessage = <StatusBanner message={notice} />;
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
    <FormGrid columns={3} className="visit-form__selection">
      <FormSection title="Asiakas" icon={UserRound} className="form-section--client">
        <SelectField
          id={fieldIds.clientId}
          label="Asiakas"
          placeholder="Valitse asiakas"
          value={draft.clientId}
          options={options.clients}
          error={errors.clientId}
          onChange={(clientId) => changeField({ clientId })}
        />
      </FormSection>

      <FormSection title="Palvelu" icon={Layers3} className="form-section--service">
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
      </FormSection>
    </FormGrid>
  );

  const dateSection = (
    <FormSection title="Suunniteltu ajankohta" icon={CalendarDays} className="form-section--date">
      <DateSelector
        choice={draft.dateChoice}
        otherDate={draft.otherDate}
        error={errors.otherDate}
        onChoice={(dateChoice) => changeField({ dateChoice })}
        onOtherDate={(otherDate) => changeField({ otherDate })}
      />
    </FormSection>
  );

  // The start and the end share one set of time choices.
  const timeSection = (
    <FormSection title="Kellonaika" icon={Clock3} className="form-section--time">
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
    </FormSection>
  );

  const noteSection = (
    <FormSection title="Muistiinpanot" icon={MessageSquare} className="form-section--note">
      <NoteField value={draft.note} error={errors.note} showHint={false} onChange={(note) => changeField({ note })} />
    </FormSection>
  );

  const actions = (
    <ActionBar ref={actionsRef}>
      {acknowledgeButton}
      <Button type="submit" icon={CircleCheck} className="visit-form__save" disabled={isSaving || needsCheck}>
        {saveLabel}
      </Button>
    </ActionBar>
  );

  // Both layouts render the same parts in the same places, so that an open time choice and the
  // note are kept when the screen turns between them. A compact screen ignores the wrapper and
  // shows the parts one below the other. A wide screen puts the day and the times on one row
  // and the note below them, full width.
  // The fieldset locks every field while a save is in progress, so that nothing typed then is lost.
  return (
    <form className="visit-form visit-planning" onSubmit={handleSubmit} noValidate aria-label="Pikamerkintä">
      <fieldset className="visit-form__lock" disabled={isSaving}>
        <legend className="sr-only">Käynnin tiedot</legend>
        {selection}
        <div className="visit-when">
          {dateSection}
          {timeSection}
        </div>
        {noteSection}
      </fieldset>
      {saveErrorMessage}
      {actions}
    </form>
  );
}
