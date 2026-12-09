import type { ReactNode } from 'react';

interface CheckboxFieldProps {
  id: string;
  label: string;
  checked: boolean;
  disabled?: boolean;
  /** A short fact shown below the row, for example that something is not saved. */
  hint?: string;
  /** A short fact shown beside the box, for example what will be saved. */
  detail?: ReactNode;
  className?: string;
  onChange: (checked: boolean) => void;
}

/** A real checkbox inside a large row, so that the whole row can be pressed. */
export function CheckboxField({
  id,
  label,
  checked,
  disabled = false,
  hint = '',
  detail = null,
  className = '',
  onChange,
}: CheckboxFieldProps) {
  const describedIds: string[] = [];
  let detailText = null;
  if (detail) {
    describedIds.push(`${id}-detail`);
    detailText = (
      <span className="visit-check__detail" id={`${id}-detail`}>
        {detail}
      </span>
    );
  }
  let hintText = null;
  if (hint) {
    describedIds.push(`${id}-hint`);
    hintText = (
      <p className="visit-mode-note visit-check__hint" id={`${id}-hint`}>
        {hint}
      </p>
    );
  }
  let describedBy: string | undefined;
  if (describedIds.length > 0) {
    describedBy = describedIds.join(' ');
  }

  return (
    <div className={`visit-check-field ${className}`.trim()}>
      <label className="visit-check" htmlFor={id}>
        <input
          id={id}
          className="visit-check__input"
          type="checkbox"
          checked={checked}
          disabled={disabled}
          aria-describedby={describedBy}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span>{label}</span>
      </label>
      {detailText}
      {hintText}
    </div>
  );
}
