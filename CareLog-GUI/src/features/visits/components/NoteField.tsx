import { useState } from 'react';
import { ChevronDown, ChevronUp, MessageSquare } from 'lucide-react';
import { useCompactLayout } from '../../../hooks/useCompactLayout';

interface NoteFieldProps {
  value: string;
  error?: string;
  /** False leaves the box without the example text, for example when a visit is planned. */
  showHint?: boolean;
  onChange: (value: string) => void;
}

const NOTE_HINT = 'Kirjaa lyhyesti, mitä tehtiin, ostokset, asiat tai havainnot…';

export function NoteField({ value, error, showHint = true, onChange }: NoteFieldProps) {
  const isCompact = useCompactLayout();
  const [isOpen, setIsOpen] = useState(false);
  // The note is optional, so a compact screen keeps it behind a button until needed.
  const isExpanded = !isCompact || isOpen || Boolean(error);
  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = 'visit-note-error';
    errorMessage = (
      <p className="form-field__error" id="visit-note-error" role="alert">
        {error}
      </p>
    );
  }

  let hint: string | undefined;
  if (showHint) {
    hint = NOTE_HINT;
  }

  let toggle = null;
  if (isCompact) {
    let ToggleIcon = ChevronDown;
    if (isExpanded) {
      ToggleIcon = ChevronUp;
    }
    let status = '';
    if (value.trim()) {
      status = 'Lisätty';
    }
    toggle = (
      <button
        type="button"
        className="visit-note__toggle"
        aria-expanded={isExpanded}
        aria-controls="visit-note-panel"
        onClick={() => setIsOpen(!isExpanded)}
      >
        <MessageSquare aria-hidden="true" />
        <span>Muistiinpanot</span>
        <span className="visit-note__status">{status}</span>
        <ToggleIcon aria-hidden="true" />
      </button>
    );
  }

  return (
    <div className="form-field visit-note">
      {toggle}
      <div id="visit-note-panel" hidden={!isExpanded}>
      <label className="sr-only" htmlFor="visit-note">
        Muistiinpanot
      </label>
      <textarea
        id="visit-note"
        className="visit-control"
        rows={4}
        placeholder={hint}
        value={value}
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        onChange={(event) => {
          // Editing clears an error, which must not close the field being typed in.
          setIsOpen(true);
          onChange(event.target.value);
        }}
      />
      </div>
      {errorMessage}
    </div>
  );
}
