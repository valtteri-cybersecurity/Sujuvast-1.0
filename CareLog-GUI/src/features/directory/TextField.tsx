import type { HTMLAttributes } from 'react';

interface TextFieldProps {
  id: string;
  label: string;
  value: string;
  error?: string;
  /** A text area of this many rows instead of a one-line field. */
  rows?: number;
  autoComplete?: string;
  inputMode?: HTMLAttributes<HTMLInputElement>['inputMode'];
  type?: 'text' | 'tel' | 'email';
  required?: boolean;
  className?: string;
  onChange: (value: string) => void;
}

/** A labelled text field of the client and service forms, with its error below it. */
export function TextField({
  id,
  label,
  value,
  error,
  rows = 0,
  autoComplete = 'off',
  inputMode,
  type = 'text',
  required = false,
  className = '',
  onChange,
}: TextFieldProps) {
  const errorId = `${id}-error`;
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

  let control;
  if (rows > 0) {
    control = (
      <textarea
        id={id}
        className="visit-control"
        rows={rows}
        value={value}
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  } else {
    control = (
      <input
        id={id}
        className="visit-control"
        type={type}
        inputMode={inputMode}
        autoComplete={autoComplete}
        value={value}
        required={required}
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }

  return (
    <div className={`form-field directory-field ${className}`.trim()}>
      <label className="form-field__label" htmlFor={id}>
        {label}
      </label>
      {control}
      {errorMessage}
    </div>
  );
}
