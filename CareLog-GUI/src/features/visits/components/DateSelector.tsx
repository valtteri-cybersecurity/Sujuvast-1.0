import { CalendarDays } from 'lucide-react';
import { FormField } from '../../../components/FormField';
import type { DateChoice } from '../../../types/visit';

const choices = [
  { id: 'today' as DateChoice, label: 'Tänään' },
  { id: 'tomorrow' as DateChoice, label: 'Huomenna' },
  { id: 'other' as DateChoice, label: 'Muu päivä' },
];

interface DateSelectorProps {
  choice: DateChoice;
  otherDate: string;
  error?: string;
  onChoice: (choice: DateChoice) => void;
  onOtherDate: (value: string) => void;
}

export function DateSelector({ choice, otherDate, error, onChoice, onOtherDate }: DateSelectorProps) {
  let dateInput = null;
  if (choice === 'other') {
    let describedBy: string | undefined;
    if (error) {
      describedBy = 'visit-date-error';
    }
    dateInput = (
      <FormField id="visit-date" label="Päivämäärä" error={error}>
        <input
          id="visit-date"
          className="visit-control visit-date__input"
          type="date"
          value={otherDate}
          aria-invalid={Boolean(error)}
          aria-describedby={describedBy}
          onChange={(event) => onOtherDate(event.target.value)}
        />
      </FormField>
    );
  }

  return (
    <div className="visit-date">
      <div className="visit-date__choices" role="group" aria-label="Päivä">
        {choices.map((item) => (
          <button
            type="button"
            key={item.id}
            className="visit-choice"
            aria-pressed={item.id === choice}
            onClick={() => onChoice(item.id)}
          >
            <CalendarDays aria-hidden="true" />
            <span>{item.label}</span>
          </button>
        ))}
      </div>
      {dateInput}
    </div>
  );
}
