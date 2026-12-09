import { CalendarPlus, CarFront, ChevronRight } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { Button } from '../../components/Button';
import { getUnavailableMessage } from '../../navigation/navigationConfig';

interface PrimaryActionButtonsProps {
  onNotify: (message: string) => void;
}

export function PrimaryActionButtons({ onNotify }: PrimaryActionButtonsProps) {
  const navigate = useNavigate();

  return (
    <div className="primary-actions" aria-label="Etusivun toiminnot">
      <Button
        icon={CalendarPlus}
        trailingIcon={ChevronRight}
        className="primary-actions__action primary-actions__visit"
        onClick={() => {
          onNotify('');
          navigate('/luo-kaynti');
        }}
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
    </div>
  );
}
