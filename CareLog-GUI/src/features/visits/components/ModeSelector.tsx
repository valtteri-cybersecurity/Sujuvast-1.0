import { CalendarDays, CircleCheck, FileText } from 'lucide-react';
import type { VisitMode } from '../../../types/visit';

const modes = [
  { id: 'quick' as VisitMode, label: 'Pikamerkintä', icon: CalendarDays },
  { id: 'detailed' as VisitMode, label: 'Laajanäkymä', icon: FileText },
  { id: 'complete' as VisitMode, label: 'Merkitse toteutuneeksi', icon: CircleCheck },
];

interface ModeSelectorProps {
  active: VisitMode;
  onSelect: (mode: VisitMode, label: string) => void;
}

export function ModeSelector({ active, onSelect }: ModeSelectorProps) {
  return (
    <div className="visit-modes" role="group" aria-label="Käynnin kirjaustapa">
      {modes.map((mode) => {
        const Icon = mode.icon;
        return (
          <button
            type="button"
            key={mode.id}
            className="visit-modes__button"
            aria-pressed={mode.id === active}
            onClick={() => onSelect(mode.id, mode.label)}
          >
            <Icon aria-hidden="true" />
            <span>{mode.label}</span>
          </button>
        );
      })}
    </div>
  );
}
