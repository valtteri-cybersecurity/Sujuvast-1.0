import type { LucideIcon } from 'lucide-react';

interface PriceFieldProps {
  value: string;
  error?: string;
  /** Shown but not usable, for example before a service is chosen. */
  disabled?: boolean;
  /** An icon before the name, where the name is shown like the headings beside it. */
  icon?: LucideIcon;
  onChange: (value: string) => void;
}

/** The hourly price. The markup is that of a form field (FormField), with room for an icon. */
export function PriceField({ value, error, disabled = false, icon: Icon, onChange }: PriceFieldProps) {
  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = 'visit-price-error';
    errorMessage = (
      <p className="form-field__error" id={describedBy} role="alert">
        {error}
      </p>
    );
  }

  let iconElement = null;
  if (Icon) {
    iconElement = <Icon className="visit-price__icon" aria-hidden="true" />;
  }

  return (
    <div className="visit-price">
      <div className="form-field">
        <label className="form-field__label" htmlFor="visit-price">
          {iconElement}
          Hinta €/h
        </label>
        <input
          id="visit-price"
          className="visit-control"
          type="text"
          inputMode="decimal"
          autoComplete="off"
          value={value}
          disabled={disabled}
          aria-invalid={Boolean(error)}
          aria-describedby={describedBy}
          onChange={(event) => onChange(event.target.value)}
        />
        {errorMessage}
      </div>
    </div>
  );
}
