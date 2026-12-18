import { useState } from 'react';
import type { ChangeEvent } from 'react';
import { Camera, FileText, Paperclip, X } from 'lucide-react';
import { checkReceiptFile } from '../completionRules';

const cameraId = 'complete-receipt-camera';
const fileId = 'complete-receipt-file';
const errorId = 'complete-receipt-error';

interface ReceiptFieldProps {
  name: string;
  onChange: (name: string) => void;
}

/**
 * Lets the user pick a receipt, but there is no receipt storage yet. Only the file
 * name is kept so that it can be shown; the content is never read or sent.
 */
export function ReceiptField({ name, onChange }: ReceiptFieldProps) {
  const [error, setError] = useState('');

  function choose(event: ChangeEvent<HTMLInputElement>, allowDocuments: boolean) {
    const input = event.target;
    let file: File | null = null;
    if (input.files && input.files.length > 0) {
      file = input.files[0];
    }
    if (file) {
      const problem = checkReceiptFile(file, allowDocuments);
      setError(problem);
      if (!problem) {
        onChange(file.name);
      }
    }
    // The input lets go of the file at once, so nothing of it stays in the page.
    input.value = '';
  }

  function remove() {
    setError('');
    onChange('');
  }

  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = errorId;
    errorMessage = (
      <p className="form-field__error" id={errorId} role="alert">
        {error}
      </p>
    );
  }

  let chosen = null;
  if (name) {
    chosen = (
      <div className="visit-receipt__chosen">
        <FileText aria-hidden="true" />
        <span className="visit-receipt__name">{name}</span>
        <button type="button" className="visit-receipt__remove" onClick={remove}>
          <X aria-hidden="true" />
          Poista kuitti
        </button>
      </div>
    );
  }

  return (
    <div className="visit-receipt">
      <h3 className="visit-subheading">Kuitti</h3>
      <div className="visit-receipt__actions">
        <input
          id={cameraId}
          className="sr-only visit-receipt__input"
          type="file"
          accept="image/*"
          capture="environment"
          aria-describedby={describedBy}
          onChange={(event) => choose(event, false)}
        />
        <label className="visit-receipt__button" htmlFor={cameraId}>
          <Camera aria-hidden="true" />
          Kuvaa kuitti
        </label>
        <input
          id={fileId}
          className="sr-only visit-receipt__input"
          type="file"
          accept="image/*,application/pdf"
          aria-describedby={describedBy}
          onChange={(event) => choose(event, true)}
        />
        <label className="visit-receipt__button" htmlFor={fileId}>
          <Paperclip aria-hidden="true" />
          Liitä tiedosto
        </label>
      </div>
      {chosen}
      {errorMessage}
      <p className="visit-receipt__notice">Kuittia ei vielä tallenneta. Kuva tai PDF, enintään 10 Mt.</p>
    </div>
  );
}
