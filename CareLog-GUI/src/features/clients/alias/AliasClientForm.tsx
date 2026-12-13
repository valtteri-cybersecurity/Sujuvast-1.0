import { useState } from 'react';
import type { FormEvent } from 'react';
import { CircleCheck, UserRound, X } from 'lucide-react';
import { ActionBar } from '../../../components/ActionBar';
import { Button } from '../../../components/Button';
import { StatusBanner } from '../../../components/StatusBanner';
import type { AliasClientRecord } from '../../../types/aliasClient';
import { DetailHeader } from '../../directory/DetailHeader';
import { TextField } from '../../directory/TextField';
import { focusFirstInvalid } from '../../visits/formFocus';
import { checkNickname } from './aliasRules';

export const NICKNAME_HINT = 'Älä käytä oikeaa nimeä, osoitetta tai yhteystietoja.';

interface AliasClientFormProps {
  /** Null for a new client. */
  client: AliasClientRecord | null;
  back: { to: string; label: string } | null;
  isSaving: boolean;
  /** The message of the last failed save, or null. */
  saveError: string | null;
  onSave: (nickname: string) => void;
  onCancel: () => void;
}

/** Adds or edits a client of the alias profile: the nickname is the only field. */
export function AliasClientForm({ client, back, isSaving, saveError, onSave, onCancel }: AliasClientFormProps) {
  let initial = '';
  let title = 'Uusi asiakas';
  let saveLabel = 'Tallenna';
  if (client) {
    initial = client.nickname;
    title = 'Muokkaa asiakasta';
    saveLabel = 'Tallenna muutokset';
  }
  if (isSaving) {
    saveLabel = 'Tallennetaan…';
  }
  const [nickname, setNickname] = useState(initial);
  const [error, setError] = useState<string | null>(null);

  function change(value: string) {
    setNickname(value);
    setError(null);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) {
      return;
    }
    const result = checkNickname(nickname);
    if (result.nickname === null) {
      setError(result.error);
      focusFirstInvalid(['nickname'], { nickname: result.error ?? '' });
      return;
    }
    onSave(result.nickname);
  }

  let saveBanner = null;
  if (saveError) {
    saveBanner = <StatusBanner variant="error" message={saveError} />;
  }

  return (
    <form className="directory-form" aria-label={title} noValidate onSubmit={submit}>
      <DetailHeader icon={UserRound} title={title} back={back} />
      <fieldset className="directory-form__fields" disabled={isSaving}>
        <TextField
          id="nickname"
          label="Kutsumanimi"
          value={nickname}
          error={error ?? undefined}
          autoComplete="off"
          required
          onChange={change}
        />
        <p className="form-field__hint">{NICKNAME_HINT}</p>
      </fieldset>

      {saveBanner}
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
