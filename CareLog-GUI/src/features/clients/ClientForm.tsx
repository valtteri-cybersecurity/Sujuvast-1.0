import { useState } from 'react';
import type { FormEvent } from 'react';
import { CircleCheck, MapPin, SlidersHorizontal, UserRound, X } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormGrid } from '../../components/FormGrid';
import { FormSection } from '../../components/FormSection';
import { StatusBanner } from '../../components/StatusBanner';
import type { ClientCreateRequest, ClientDraft, ClientErrors, ClientRecord } from '../../types/client';
import type { ServiceRecord } from '../../types/service';
import { DetailHeader } from '../directory/DetailHeader';
import { SAVE_ERROR_MESSAGE } from '../directory/directoryRules';
import { TextField } from '../directory/TextField';
import { CheckboxField } from '../visits/components/CheckboxField';
import { DisclosureButton } from '../visits/components/DisclosureButton';
import { focusFirstInvalid } from '../visits/formFocus';
import { buildClientRequest, clientFieldOrder, createClientDraft } from './clientRules';

const MORE_PANEL_ID = 'client-form-more';

interface ClientFormProps {
  /** Null for a new client. */
  client: ClientRecord | null;
  services: ServiceRecord[];
  /** False while the data source cannot link services to a client. */
  canLinkServices: boolean;
  back: { to: string; label: string } | null;
  isSaving: boolean;
  saveFailed: boolean;
  onSave: (request: ClientCreateRequest, serviceIds: number[]) => void;
  onCancel: () => void;
}

/** The services that can be linked: the active ones and any archived one already linked. */
function linkableServices(services: ServiceRecord[], linkedIds: number[]): ServiceRecord[] {
  const linkable: ServiceRecord[] = [];
  for (const service of services) {
    if (!service.archived || linkedIds.includes(service.id)) {
      linkable.push(service);
    }
  }
  return linkable;
}

/**
 * Adds or edits a client. The name, the phone and the address are on the first screen; the
 * email and the linked services are in the additional options.
 */
export function ClientForm({
  client,
  services,
  canLinkServices,
  back,
  isSaving,
  saveFailed,
  onSave,
  onCancel,
}: ClientFormProps) {
  const [draft, setDraft] = useState<ClientDraft>(() => createClientDraft(client));
  const [errors, setErrors] = useState<ClientErrors>({});
  const [isMoreOpen, setIsMoreOpen] = useState(false);
  const [initialIds] = useState<number[]>(() => createClientDraft(client).serviceIds);

  function change(changes: Partial<ClientDraft>) {
    setDraft({ ...draft, ...changes });
    // Editing a field clears its error.
    const nextErrors: ClientErrors = { ...errors };
    for (const key of Object.keys(changes)) {
      delete nextErrors[key as keyof ClientErrors];
    }
    setErrors(nextErrors);
  }

  function toggleService(serviceId: number, checked: boolean) {
    const ids: number[] = [];
    for (const id of draft.serviceIds) {
      if (id !== serviceId) {
        ids.push(id);
      }
    }
    if (checked) {
      ids.push(serviceId);
    }
    change({ serviceIds: ids });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const result = buildClientRequest(draft);
    setErrors(result.errors);
    if (!result.request) {
      if (result.errors.email) {
        setIsMoreOpen(true);
      }
      focusFirstInvalid(clientFieldOrder, result.errors);
      return;
    }
    onSave(result.request, draft.serviceIds);
  }

  let title = 'Uusi asiakas';
  if (client) {
    title = 'Muokkaa asiakasta';
  }

  const isMoreExpanded = isMoreOpen || Boolean(errors.email);
  let moreStatus = '';
  if (draft.serviceIds.length === 1) {
    moreStatus = '1 palvelu';
  } else if (draft.serviceIds.length > 1) {
    moreStatus = `${draft.serviceIds.length} palvelua`;
  }

  let serviceChoices = <p className="directory-section__empty">Ei palveluita.</p>;
  const linkable = linkableServices(services, initialIds);
  if (linkable.length > 0) {
    serviceChoices = (
      <div className="directory-form__checks">
        {linkable.map((service) => {
          let label = service.name;
          if (service.archived) {
            label = `${service.name} (arkistoitu)`;
          }
          return (
            <CheckboxField
              key={service.id}
              id={`client-service-${service.id}`}
              label={label}
              checked={draft.serviceIds.includes(service.id)}
              onChange={(checked) => toggleService(service.id, checked)}
            />
          );
        })}
      </div>
    );
  }

  let serviceGroup = null;
  if (canLinkServices) {
    serviceGroup = (
      <fieldset className="directory-form__group">
        <legend className="form-field__label">Palvelut</legend>
        {serviceChoices}
      </fieldset>
    );
  }

  let saveError = null;
  if (saveFailed) {
    saveError = <StatusBanner variant="error" message={SAVE_ERROR_MESSAGE} />;
  }

  let saveLabel = 'Tallenna';
  if (client) {
    saveLabel = 'Tallenna muutokset';
  }
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }

  return (
    <form className="directory-form" aria-label={title} noValidate onSubmit={submit}>
      <DetailHeader icon={UserRound} title={title} back={back} />
      <fieldset className="directory-form__fields" disabled={isSaving}>
        <FormGrid columns={2}>
          <FormSection title="Perustiedot" icon={UserRound}>
            <div className="directory-form__pair">
              <TextField
                id="firstName"
                label="Etunimi"
                value={draft.firstName}
                error={errors.firstName}
                autoComplete="off"
                required
                onChange={(firstName) => change({ firstName })}
              />
              <TextField
                id="lastName"
                label="Sukunimi"
                value={draft.lastName}
                error={errors.lastName}
                autoComplete="off"
                required
                onChange={(lastName) => change({ lastName })}
              />
            </div>
            <TextField
              id="phone"
              label="Puhelin"
              type="tel"
              inputMode="tel"
              value={draft.phone}
              error={errors.phone}
              onChange={(phone) => change({ phone })}
            />
          </FormSection>
          <FormSection title="Osoite" icon={MapPin}>
            <TextField
              id="streetAddress"
              label="Katuosoite"
              value={draft.streetAddress}
              error={errors.streetAddress}
              onChange={(streetAddress) => change({ streetAddress })}
            />
            <div className="directory-form__pair directory-form__pair--postal">
              <TextField
                id="postalCode"
                label="Postinumero"
                inputMode="numeric"
                value={draft.postalCode}
                error={errors.postalCode}
                onChange={(postalCode) => change({ postalCode })}
              />
              <TextField
                id="city"
                label="Postitoimipaikka"
                value={draft.city}
                error={errors.city}
                onChange={(city) => change({ city })}
              />
            </div>
          </FormSection>
        </FormGrid>

        <div className="directory-form__more">
          <DisclosureButton
            id={`${MORE_PANEL_ID}-toggle`}
            controls={MORE_PANEL_ID}
            label="Lisävalinnat"
            icon={SlidersHorizontal}
            isExpanded={isMoreExpanded}
            status={moreStatus}
            onToggle={() => setIsMoreOpen(!isMoreExpanded)}
          />
          <div id={MORE_PANEL_ID} className="directory-form__more-panel" hidden={!isMoreExpanded}>
            <TextField
              id="email"
              label="Sähköposti"
              type="email"
              inputMode="email"
              value={draft.email}
              error={errors.email}
              onChange={(email) => change({ email })}
            />
            {serviceGroup}
          </div>
        </div>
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
