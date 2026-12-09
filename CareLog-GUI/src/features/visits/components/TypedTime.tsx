import type { KeyboardEvent } from 'react';
import { formatTime, parseTime } from '../visitTime';

interface TypedTimeProps {
  id: string;
  /** The name of the time, for example Alkamisaika; read after "Kirjoita aika". */
  label: string;
  value: string;
  hidden: boolean;
  invalid: boolean;
  describedBy?: string;
  placeholder: string;
  /** Called on every typed change; the caller also passes the value on. */
  onType: (value: string) => void;
  /** The tidied value when the field is left. */
  onChange: (value: string) => void;
  /** In a drop-down the keyboard's Enter confirms the time instead of saving the form. */
  confirmOnEnter: boolean;
  onConfirm: () => void;
}

/** The typed time of a time field. Typed shorthand such as 930 is tidied to 09:30 when left. */
export function TypedTime({
  id,
  label,
  value,
  hidden,
  invalid,
  describedBy,
  placeholder,
  onType,
  onChange,
  confirmOnEnter,
  onConfirm,
}: TypedTimeProps) {
  function tidyValue() {
    const minutes = parseTime(value);
    // An unchanged value is left alone, so visiting the field does not clear its error.
    if (minutes !== null && formatTime(minutes) !== value) {
      onChange(formatTime(minutes));
    }
  }

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === 'Enter' && confirmOnEnter) {
      event.preventDefault();
      onConfirm();
    }
  }

  return (
    <div className="visit-time__typed" hidden={hidden}>
      <label htmlFor={id}>
        Kirjoita aika<span className="sr-only">: {label}</span>
      </label>
      <input
        id={id}
        className="visit-control"
        type="text"
        inputMode="numeric"
        autoComplete="off"
        placeholder={placeholder}
        maxLength={5}
        value={value}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        onChange={(event) => onType(event.target.value)}
        onKeyDown={handleKeyDown}
        onBlur={tidyValue}
      />
    </div>
  );
}
