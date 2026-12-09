import { TimeField } from './TimeField';

interface MomentFieldsProps {
  /** The id of the time field. The date field adds -date to it. */
  id: string;
  dateLabel: string;
  timeLabel: string;
  date: string;
  time: string;
  /** The latest day that can be chosen, YYYY-MM-DD. */
  maxDate: string;
  dateError?: string;
  timeError?: string;
  onDate: (value: string) => void;
  onTime: (value: string) => void;
}

/** One moment as a calendar day and a time, side by side. */
export function MomentFields({
  id,
  dateLabel,
  timeLabel,
  date,
  time,
  maxDate,
  dateError,
  timeError,
  onDate,
  onTime,
}: MomentFieldsProps) {
  const dateId = `${id}-date`;
  let describedBy: string | undefined;
  let errorMessage = null;
  if (dateError) {
    describedBy = `${dateId}-error`;
    errorMessage = (
      <p className="form-field__error" id={describedBy} role="alert">
        {dateError}
      </p>
    );
  }

  return (
    <div className="visit-moment">
      <div className="form-field visit-moment__date">
        <label className="form-field__label visit-moment__label" htmlFor={dateId}>
          {dateLabel}
        </label>
        <input
          id={dateId}
          className="visit-control visit-moment__input"
          type="date"
          min="1900-01-01"
          max={maxDate}
          value={date}
          aria-invalid={Boolean(dateError)}
          aria-describedby={describedBy}
          onChange={(event) => onDate(event.target.value)}
        />
        {errorMessage}
      </div>
      <TimeField id={id} label={timeLabel} value={time} error={timeError} onChange={onTime} />
    </div>
  );
}
