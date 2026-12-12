import { useState } from 'react';
import type { FormEvent } from 'react';
import { CircleCheck, Euro, Info, Layers3, X } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormGrid } from '../../components/FormGrid';
import { FormSection } from '../../components/FormSection';
import { StatusBanner } from '../../components/StatusBanner';
import type { ServiceCreateRequest, ServiceDraft, ServiceErrors, ServiceRecord } from '../../types/service';
import { DetailHeader } from '../directory/DetailHeader';
import { SAVE_ERROR_MESSAGE } from '../directory/directoryRules';
import { TextField } from '../directory/TextField';
import { focusFirstInvalid } from '../visits/formFocus';
import { buildServiceRequest, createServiceDraft, serviceFieldOrder } from './serviceRules';

interface ServiceFormProps {
  /** Null for a new service. */
  service: ServiceRecord | null;
  back: { to: string; label: string } | null;
  isSaving: boolean;
  saveFailed: boolean;
  onSave: (request: ServiceCreateRequest) => void;
  onCancel: () => void;
}

/** Adds or edits a service: its name, hourly price and description. */
export function ServiceForm({ service, back, isSaving, saveFailed, onSave, onCancel }: ServiceFormProps) {
  const [draft, setDraft] = useState<ServiceDraft>(() => createServiceDraft(service));
  const [errors, setErrors] = useState<ServiceErrors>({});

  function change(changes: Partial<ServiceDraft>) {
    setDraft({ ...draft, ...changes });
    // Editing a field clears its error.
    const nextErrors: ServiceErrors = { ...errors };
    for (const key of Object.keys(changes)) {
      delete nextErrors[key as keyof ServiceErrors];
    }
    setErrors(nextErrors);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const result = buildServiceRequest(draft);
    setErrors(result.errors);
    if (!result.request) {
      focusFirstInvalid(serviceFieldOrder, result.errors);
      return;
    }
    onSave(result.request);
  }

  let title = 'Uusi palvelu';
  if (service) {
    title = 'Muokkaa palvelua';
  }

  let saveError = null;
  if (saveFailed) {
    saveError = <StatusBanner variant="error" message={SAVE_ERROR_MESSAGE} />;
  }

  let saveLabel = 'Tallenna';
  if (service) {
    saveLabel = 'Tallenna muutokset';
  }
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }

  return (
    <form className="directory-form" aria-label={title} noValidate onSubmit={submit}>
      <DetailHeader icon={Layers3} title={title} back={back} />
      <fieldset className="directory-form__fields" disabled={isSaving}>
        <FormGrid columns={2} className="directory-form__service-grid">
          <FormSection title="Palvelun tiedot" icon={Info}>
            <TextField
              id="name"
              label="Palvelun nimi"
              value={draft.name}
              error={errors.name}
              required
              onChange={(name) => change({ name })}
            />
            <TextField
              id="description"
              label="Kuvaus"
              rows={3}
              value={draft.description}
              error={errors.description}
              onChange={(description) => change({ description })}
            />
          </FormSection>
          <FormSection title="Hinnoittelu" icon={Euro}>
            <TextField
              id="hourlyRate"
              label="Hinta €/h"
              inputMode="decimal"
              value={draft.hourlyRate}
              error={errors.hourlyRate}
              className="directory-field--price"
              onChange={(hourlyRate) => change({ hourlyRate })}
            />
          </FormSection>
        </FormGrid>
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
