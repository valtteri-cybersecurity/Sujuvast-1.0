import { useState } from 'react';
import type { ChangeEvent, FormEvent } from 'react';
import { Camera, ChevronDown, ChevronUp, FileText, Paperclip, Save, X } from 'lucide-react';
import { Button } from '../../components/Button';
import { FormField } from '../../components/FormField';
import type { ReceiptCategory, ReceiptClientOption, ReceiptCostClass, ReceiptCreateRequest } from '../../types/receipt';
import { checkReceiptFile } from '../visits/completionRules';
import {
  CATEGORY_LABELS,
  COST_CLASSES,
  COST_CLASS_LABELS,
  buildReceiptRequest,
  emptyDraft,
} from './receiptRules';
import type { ReceiptDraft, ReceiptDraftErrors } from './receiptRules';

const CATEGORIES: ReceiptCategory[] = ['company', 'customer'];

interface ReceiptFormProps {
  /** Merchant, notes and files are shown only when the server can protect them. */
  protectedFieldsEnabled: boolean;
  clientOptions: ReceiptClientOption[];
  /** A receipt of a visit: the client comes from the visit, so no client is asked. */
  linkedToVisit?: boolean;
  /**
   * Inside another form (the visit completion) the receipt form is a group, not a form of
   * its own: nested forms are not allowed.
   */
  embedded?: boolean;
  /** The text of the save button; the default depends on the chosen file. */
  submitLabel?: string;
  isSaving: boolean;
  saveError: string | null;
  onSave: (request: ReceiptCreateRequest, file: File | null) => void;
  onCancel: () => void;
}

/**
 * The one receipt form of Kuittivarasto and of the visit completion. Compact on purpose: the
 * amount, the day and the kind first, the rest under Lisätiedot.
 */
export function ReceiptForm({
  protectedFieldsEnabled,
  clientOptions,
  linkedToVisit = false,
  embedded = false,
  submitLabel,
  isSaving,
  saveError,
  onSave,
  onCancel,
}: ReceiptFormProps) {
  const [draft, setDraft] = useState<ReceiptDraft>(() => emptyDraft(new Date(), linkedToVisit));
  const [errors, setErrors] = useState<ReceiptDraftErrors>({});
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState('');
  const [moreOpen, setMoreOpen] = useState(false);

  function change(changes: Partial<ReceiptDraft>) {
    setDraft((current) => ({ ...current, ...changes }));
  }

  function choose(event: ChangeEvent<HTMLInputElement>, allowDocuments: boolean) {
    const input = event.target;
    let chosen: File | null = null;
    if (input.files && input.files.length > 0) {
      chosen = input.files[0];
    }
    if (chosen) {
      const problem = checkReceiptFile(chosen, allowDocuments);
      setFileError(problem);
      if (!problem) {
        setFile(chosen);
      }
    }
    input.value = '';
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    save();
  }

  function save() {
    if (isSaving) {
      return;
    }
    const built = buildReceiptRequest(draft, protectedFieldsEnabled, linkedToVisit);
    setErrors(built.errors);
    if (built.request) {
      onSave(built.request, file);
    }
  }

  let fileActions = null;
  if (protectedFieldsEnabled) {
    let chosen = null;
    if (file) {
      chosen = (
        <div className="receipt-form__chosen">
          <FileText aria-hidden="true" />
          <span className="receipt-form__file-name">{file.name}</span>
          <button type="button" className="receipt-form__remove" onClick={() => setFile(null)}>
            <X aria-hidden="true" />
            Poista
          </button>
        </div>
      );
    }
    let fileErrorText = null;
    if (fileError) {
      fileErrorText = (
        <p className="form-field__error" role="alert">
          {fileError}
        </p>
      );
    }
    fileActions = (
      <div className="receipt-form__files">
        <input
          id="receipt-camera"
          className="sr-only"
          type="file"
          accept="image/*"
          capture="environment"
          onChange={(event) => choose(event, false)}
        />
        <label className="receipt-form__file-button" htmlFor="receipt-camera">
          <Camera aria-hidden="true" />
          Kuvaa kuitti
        </label>
        <input
          id="receipt-file"
          className="sr-only"
          type="file"
          accept="image/jpeg,image/png,application/pdf"
          onChange={(event) => choose(event, true)}
        />
        <label className="receipt-form__file-button" htmlFor="receipt-file">
          <Paperclip aria-hidden="true" />
          Valitse kuva tai PDF
        </label>
        {chosen}
        {fileErrorText}
      </div>
    );
  }

  let merchantField = null;
  if (protectedFieldsEnabled) {
    merchantField = (
      <FormField id="receipt-merchant" label="Ostopaikka" error={errors.merchant}>
        <input
          id="receipt-merchant"
          className="receipt-input"
          type="text"
          maxLength={120}
          autoComplete="off"
          value={draft.merchant}
          onChange={(event) => change({ merchant: event.target.value })}
        />
      </FormField>
    );
  }

  let clientField = null;
  if (!linkedToVisit && draft.category === 'customer') {
    clientField = (
      <FormField id="receipt-client" label="Asiakas" error={errors.clientId}>
        <select
          id="receipt-client"
          className="receipt-input"
          value={draft.clientId === null ? '' : String(draft.clientId)}
          onChange={(event) => {
            const value = event.target.value;
            change({ clientId: value === '' ? null : Number(value) });
          }}
        >
          <option value="">Valitse asiakas</option>
          {clientOptions.map((option) => (
            <option key={option.id} value={String(option.id)}>
              {option.label}
            </option>
          ))}
        </select>
      </FormField>
    );
  }

  let notesField = null;
  if (protectedFieldsEnabled) {
    notesField = (
      <FormField id="receipt-notes" label="Muistiinpano" error={errors.notes}>
        <textarea
          id="receipt-notes"
          className="receipt-input"
          rows={3}
          maxLength={500}
          value={draft.notes}
          onChange={(event) => change({ notes: event.target.value })}
        />
      </FormField>
    );
  }

  let more = null;
  if (moreOpen) {
    more = (
      <div className="receipt-form__more">
        <FormField id="receipt-cost-class" label="Kululuokka">
          <select
            id="receipt-cost-class"
            className="receipt-input"
            value={draft.costClass ?? ''}
            onChange={(event) => {
              const value = event.target.value;
              change({ costClass: value === '' ? null : (value as ReceiptCostClass) });
            }}
          >
            <option value="">Ei valittu</option>
            {COST_CLASSES.map((costClass) => (
              <option key={costClass} value={costClass}>
                {COST_CLASS_LABELS[costClass]}
              </option>
            ))}
          </select>
        </FormField>
        {notesField}
      </div>
    );
  }

  let saveErrorText = null;
  if (saveError) {
    saveErrorText = (
      <p className="form-field__error" role="alert">
        {saveError}
      </p>
    );
  }

  let saveLabel = 'Tallenna kuitti';
  if (protectedFieldsEnabled && file === null) {
    saveLabel = 'Tallenna ilman liitettä';
  }
  if (submitLabel) {
    saveLabel = submitLabel;
  }

  const fields = (
    <>
      {fileActions}
      {merchantField}
      <FormField id="receipt-amount" label="Summa (€)" error={errors.amount}>
        <input
          id="receipt-amount"
          className="receipt-input"
          type="text"
          inputMode="decimal"
          autoComplete="off"
          placeholder="0,00"
          value={draft.amount}
          onChange={(event) => change({ amount: event.target.value })}
        />
      </FormField>
      <FormField id="receipt-date" label="Päivä" error={errors.expenseDate}>
        <input
          id="receipt-date"
          className="receipt-input"
          type="date"
          value={draft.expenseDate}
          onChange={(event) => change({ expenseDate: event.target.value })}
        />
      </FormField>
      <fieldset className="receipt-form__kind">
        <legend>Kulun tyyppi</legend>
        {CATEGORIES.map((category) => (
          <button
            key={category}
            type="button"
            className="receipt-form__kind-button"
            aria-pressed={draft.category === category}
            onClick={() => change({ category, clientId: category === 'company' ? null : draft.clientId })}
          >
            {CATEGORY_LABELS[category]}
          </button>
        ))}
      </fieldset>
      {clientField}
      <button
        type="button"
        className="receipt-form__more-toggle"
        aria-expanded={moreOpen}
        onClick={() => setMoreOpen(!moreOpen)}
      >
        Lisätiedot
        {moreOpen ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
      </button>
      {more}
      {saveErrorText}
    </>
  );

  if (embedded) {
    return (
      <div className="receipt-form" role="group" aria-label="Kuitti">
        {fields}
        <div className="receipt-form__actions">
          <Button type="button" variant="primary" icon={Save} disabled={isSaving} fullWidth onClick={save}>
            {saveLabel}
          </Button>
          <Button type="button" variant="secondary" onClick={onCancel} disabled={isSaving} fullWidth>
            Peruuta
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form className="receipt-form" onSubmit={submit} noValidate>
      {fields}
      <div className="receipt-form__actions">
        <Button type="submit" variant="primary" icon={Save} disabled={isSaving} fullWidth>
          {saveLabel}
        </Button>
        <Button type="button" variant="secondary" onClick={onCancel} disabled={isSaving} fullWidth>
          Peruuta
        </Button>
      </div>
    </form>
  );
}
