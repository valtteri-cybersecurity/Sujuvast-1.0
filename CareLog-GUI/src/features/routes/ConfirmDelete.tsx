import { useId } from 'react';
import type { ReactNode } from 'react';
import { Trash2 } from 'lucide-react';
import { Button } from '../../components/Button';
import { CalendarDialog } from '../calendar/CalendarDialog';

interface ConfirmDeleteProps {
  title: string;
  /** The name of what is deleted. */
  subtitle: string;
  text: string;
  confirmLabel: string;
  isBusy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  children?: ReactNode;
}

/**
 * Asks before something is deleted. It reuses the shared modal of the calendar: the focus stays
 * inside, Escape cancels and the focus returns to where it was.
 */
export function ConfirmDelete({ title, subtitle, text, confirmLabel, isBusy, onCancel, onConfirm, children }: ConfirmDeleteProps) {
  const textId = useId();
  return (
    <CalendarDialog title={title} subtitle={subtitle} onClose={onCancel} role="alertdialog" describedBy={textId}>
      <p className="calendar-dialog__text" id={textId}>
        {text}
      </p>
      {children}
      <div className="calendar-detail__actions">
        <Button variant="secondary" onClick={onCancel}>
          Peruuta
        </Button>
        <Button variant="brand" icon={Trash2} onClick={onConfirm} disabled={isBusy}>
          {confirmLabel}
        </Button>
      </div>
    </CalendarDialog>
  );
}
