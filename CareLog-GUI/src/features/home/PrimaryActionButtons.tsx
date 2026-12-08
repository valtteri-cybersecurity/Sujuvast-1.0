import { CalendarDays, CalendarPlus, CarFront, ChevronRight } from 'lucide-react';
import { Button } from '../../components/Button';
import { getUnavailableMessage } from '../../navigation/navigationConfig';

interface PrimaryActionButtonsProps {
  onNotify: (message: string) => void;
}

export function PrimaryActionButtons({ onNotify }: PrimaryActionButtonsProps) {
  return (
    <div className="primary-actions" aria-label="Etusivun toiminnot">
      <Button
        icon={CalendarPlus}
        trailingIcon={ChevronRight}
        className="primary-actions__action primary-actions__visit"
        onClick={() => onNotify(getUnavailableMessage('Luo käynti'))}
      >
        Luo käynti
      </Button>
      <Button
        icon={CarFront}
        trailingIcon={ChevronRight}
        className="primary-actions__action primary-actions__trip"
        onClick={() => onNotify(getUnavailableMessage('Luo matka'))}
      >
        Luo matka
      </Button>
      <Button
        variant="secondary"
        icon={CalendarDays}
        trailingIcon={ChevronRight}
        className="primary-actions__action primary-actions__week"
        onClick={() => onNotify(getUnavailableMessage('Viikkosuunnitelma'))}
      >
        Viikkosuunnitelma
      </Button>
    </div>
  );
}
