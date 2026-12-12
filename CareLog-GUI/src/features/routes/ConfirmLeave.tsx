import { useId } from 'react';
import { X } from 'lucide-react';
import { Button } from '../../components/Button';
import { CalendarDialog } from '../calendar/CalendarDialog';

interface ConfirmLeaveProps {
  onStay: () => void;
  onLeave: () => void;
}

/**
 * Asks before an open form with unsaved changes is left. Staying is the safe answer: Escape and
 * the first button keep the form as it is.
 */
export function ConfirmLeave({ onStay, onLeave }: ConfirmLeaveProps) {
  const textId = useId();
  return (
    <CalendarDialog title="Hylätäänkö muutokset?" onClose={onStay} role="alertdialog" describedBy={textId}>
      <p className="calendar-dialog__text" id={textId}>
        Tallentamattomat muutokset menetetään.
      </p>
      <div className="calendar-detail__actions">
        <Button variant="secondary" onClick={onStay}>
          Jatka muokkausta
        </Button>
        <Button variant="brand" icon={X} onClick={onLeave}>
          Hylkää muutokset
        </Button>
      </div>
    </CalendarDialog>
  );
}
