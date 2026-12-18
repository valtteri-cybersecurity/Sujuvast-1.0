import { ChevronDown, ChevronUp } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

interface DisclosureButtonProps {
  id: string;
  controls: string;
  label: string;
  icon: LucideIcon;
  isExpanded: boolean;
  /** A short state shown at the end, for example how many rows are filled. */
  status?: string;
  /** A second line below the label, for example the chosen route. */
  detail?: string;
  onToggle: () => void;
}

/**
 * Opens and closes an optional part of a form. It has the same structure and classes as
 * the note button of quick entry, so that every collapsible row looks alike.
 */
export function DisclosureButton({
  id,
  controls,
  label,
  icon: Icon,
  isExpanded,
  status = '',
  detail = '',
  onToggle,
}: DisclosureButtonProps) {
  let ToggleIcon = ChevronDown;
  if (isExpanded) {
    ToggleIcon = ChevronUp;
  }

  let text = <span>{label}</span>;
  if (detail) {
    text = (
      <span className="visit-disclosure__text">
        <span className="visit-disclosure__label">{label}</span>
        <span className="visit-disclosure__detail">{detail}</span>
      </span>
    );
  }

  return (
    <button
      type="button"
      id={id}
      className="visit-note__toggle visit-disclosure"
      aria-expanded={isExpanded}
      aria-controls={controls}
      onClick={onToggle}
    >
      <Icon aria-hidden="true" />
      {text}
      <span className="visit-note__status">{status}</span>
      <ToggleIcon aria-hidden="true" />
    </button>
  );
}
