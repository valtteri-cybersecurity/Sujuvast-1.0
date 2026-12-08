import { useState } from 'react';
import type { InputHTMLAttributes } from 'react';
import { Eye, EyeOff, LockKeyhole } from 'lucide-react';

interface PasswordInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> {
  invalid?: boolean;
  describedBy?: string;
}

export function PasswordInput({ invalid = false, describedBy, ...inputProps }: PasswordInputProps) {
  const [isVisible, setIsVisible] = useState(false);
  const shellClasses = ['text-input-shell', 'password-input'];
  if (invalid) {
    shellClasses.push('text-input-shell--error');
  }

  let inputType = 'password';
  let visibilityLabel = 'Näytä salasana';
  let VisibilityIcon = Eye;
  if (isVisible) {
    inputType = 'text';
    visibilityLabel = 'Piilota salasana';
    VisibilityIcon = EyeOff;
  }

  return (
    <div className={shellClasses.join(' ')}>
      <LockKeyhole className="text-input-shell__icon" aria-hidden="true" />
      <span className="text-input-shell__divider" aria-hidden="true" />
      <input
        className="text-input-shell__input"
        type={inputType}
        autoComplete="current-password"
        aria-invalid={invalid}
        aria-describedby={describedBy}
        {...inputProps}
      />
      <button
        type="button"
        className="password-input__toggle"
        aria-label={visibilityLabel}
        aria-pressed={isVisible}
        onClick={() => setIsVisible(!isVisible)}
      >
        <VisibilityIcon aria-hidden="true" />
      </button>
    </div>
  );
}
