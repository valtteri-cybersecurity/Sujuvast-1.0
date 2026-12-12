import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { CircleCheck, Info, MapPin, Search, X } from 'lucide-react';
import { ActionBar } from '../../components/ActionBar';
import { Button } from '../../components/Button';
import { FormSection } from '../../components/FormSection';
import { StatusBanner } from '../../components/StatusBanner';
import type { ErrandPlace, FieldErrors, SavedPlace } from '../../types/visit';
import { DetailHeader } from '../directory/DetailHeader';
import { SAVE_ERROR_MESSAGE } from '../directory/directoryRules';
import { TextField } from '../directory/TextField';
import { AddPlacePanel } from '../visits/components/AddPlacePanel';
import type { ErrandSearchProvider } from '../visits/visitGateway';
import { focusField, focusFirstInvalid } from '../visits/formFocus';
import { SearchSelect } from './SearchSelect';
import { buildPlaceRequest, draftFromPlace, placeFieldIds, placeFieldOrder } from './routeRegisterRules';
import type { PlaceChoice, PlaceDraft } from './routeRegisterRules';
import type { PlaceRequest, RouteClient } from './routeGateway';

const SEARCH_TOGGLE_ID = 'place-search-toggle';

interface PlaceFormProps {
  /** Null for a new place. */
  place: SavedPlace | null;
  places: SavedPlace[];
  clients: RouteClient[];
  search: ErrandSearchProvider | null;
  back: { to: string; label: string } | null;
  isSaving: boolean;
  saveFailed: boolean;
  onSave: (request: PlaceRequest) => void;
  onCancel: () => void;
  /** Tells whether the form differs from what it was opened with. */
  onDirtyChange: (dirty: boolean) => void;
}

/**
 * Adds or edits an errand place: the user's own name, the official name, the address and an
 * optional client. A place can be found with the search, whose results are examples only.
 */
export function PlaceForm({
  place,
  places,
  clients,
  search,
  back,
  isSaving,
  saveFailed,
  onSave,
  onCancel,
  onDirtyChange,
}: PlaceFormProps) {
  const [draft, setDraft] = useState<PlaceDraft>(() => draftFromPlace(place));
  const [errors, setErrors] = useState<FieldErrors>({});

  // The form tells the page when it has changes, and that it has none once it is closed.
  const [openedWith] = useState(() => JSON.stringify(draft));
  const isDirty = JSON.stringify(draft) !== openedWith;
  useEffect(() => {
    onDirtyChange(isDirty);
  }, [isDirty, onDirtyChange]);
  useEffect(() => () => onDirtyChange(false), [onDirtyChange]);
  const [isSearchOpen, setIsSearchOpen] = useState(false);

  function change(changes: Partial<PlaceDraft>, editedIds: string[]) {
    setDraft({ ...draft, ...changes });
    const remaining: FieldErrors = { ...errors };
    for (const id of editedIds) {
      delete remaining[id];
    }
    setErrors(remaining);
  }

  function chooseClient(value: string) {
    let clientId: number | null = null;
    for (const client of clients) {
      if (String(client.id) === value) {
        clientId = client.id;
      }
    }
    change({ clientId }, [placeFieldIds.client]);
  }

  /** A found place fills the official name and the address; the user's own name becomes the alias. */
  async function takeFound(found: ErrandPlace | null, name: string) {
    const changes: Partial<PlaceDraft> = { alias: name };
    const edited = [placeFieldIds.alias];
    if (found) {
      changes.officialName = found.name;
      changes.address = found.address;
      changes.found = found;
      edited.push(placeFieldIds.officialName, placeFieldIds.address);
    }
    change(changes, edited);
    setIsSearchOpen(false);
    window.setTimeout(() => focusField(placeFieldIds.alias), 0);
  }

  function closeSearch() {
    setIsSearchOpen(false);
    window.setTimeout(() => focusField(SEARCH_TOGGLE_ID), 0);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    let exceptId = '';
    if (place) {
      exceptId = place.id;
    }
    const reserved: string[] = [];
    for (const client of clients) {
      reserved.push(client.name);
    }
    const result = buildPlaceRequest(draft, places, exceptId, reserved);
    setErrors(result.errors);
    if (!result.request) {
      focusFirstInvalid(placeFieldOrder, result.errors);
      return;
    }
    onSave(result.request);
  }

  const clientChoices: PlaceChoice[] = [];
  for (const client of clients) {
    clientChoices.push({ value: String(client.id), label: client.name, detail: '' });
  }
  let clientValue = '';
  if (draft.clientId !== null) {
    clientValue = String(draft.clientId);
  }

  let title = 'Uusi asiointikohde';
  if (place) {
    title = 'Muokkaa kohdetta';
  }
  let saveLabel = 'Tallenna kohde';
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }
  let saveError = null;
  if (saveFailed) {
    saveError = <StatusBanner variant="error" message={SAVE_ERROR_MESSAGE} />;
  }

  let searchPanel = null;
  if (isSearchOpen) {
    searchPanel = (
      <AddPlacePanel
        idPrefix="place-find"
        search={search}
        area=""
        resultTag="Esimerkkihakutulos"
        addLabel="Käytä kohdetta"
        onAdd={takeFound}
        onCancel={closeSearch}
      />
    );
  }

  return (
    <form className="directory-form routes-form" aria-label={title} noValidate onSubmit={submit}>
      <DetailHeader icon={MapPin} title={title} back={back} />
      <fieldset className="directory-form__fields" disabled={isSaving}>
        <FormSection title="Kohteen tiedot" icon={Info}>
          <div className="routes-form__find">
            <button
              type="button"
              id={SEARCH_TOGGLE_ID}
              className="visit-legs__add"
              aria-expanded={isSearchOpen}
              onClick={() => setIsSearchOpen(!isSearchOpen)}
            >
              <Search aria-hidden="true" />
              Hae kohde
            </button>
            {searchPanel}
          </div>
          <div className="routes-form__pair">
            <TextField
              id={placeFieldIds.alias}
              label="Oma nimi"
              value={draft.alias}
              error={errors[placeFieldIds.alias]}
              required
              onChange={(alias) => change({ alias }, [placeFieldIds.alias])}
            />
            <SearchSelect
              id={placeFieldIds.client}
              label="Asiakas"
              value={clientValue}
              choices={clientChoices}
              emptyLabel="Yleinen kohde"
              placeholder="Yleinen kohde"
              error={errors[placeFieldIds.client]}
              onChange={chooseClient}
            />
          </div>
          <div className="routes-form__pair">
            <TextField
              id={placeFieldIds.officialName}
              label="Virallinen nimi"
              value={draft.officialName}
              error={errors[placeFieldIds.officialName]}
              onChange={(officialName) => change({ officialName }, [placeFieldIds.officialName])}
            />
            <TextField
              id={placeFieldIds.address}
              label="Osoite"
              value={draft.address}
              error={errors[placeFieldIds.address]}
              autoComplete="off"
              onChange={(address) => change({ address }, [placeFieldIds.address])}
            />
          </div>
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
