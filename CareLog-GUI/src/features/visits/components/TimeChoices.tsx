import { useEffect, useRef } from 'react';
import { ChevronLeft } from 'lucide-react';
import { HOUR_CHOICES } from '../visitRules';

const MINUTE_CHOICES = ['00', '15', '30', '45'];

interface TimeChoicesProps {
  /** The name of the time being chosen, for example Alkamisaika. */
  label: string;
  value: string;
  /** The hour chosen in the first step, or null while the hours are shown. */
  pickedHour: string | null;
  onPickHour: (hour: string | null) => void;
  /** Called with the whole time when its minutes are chosen. */
  onChoose: (time: string) => void;
}

/**
 * The two steps of choosing a time: the hours, then the four quarters of the chosen hour,
 * with a way back to the hours. Every time field uses these same steps.
 */
export function TimeChoices({ label, value, pickedHour, onPickHour, onChoose }: TimeChoicesProps) {
  const choicesRef = useRef<HTMLDivElement>(null);
  // The pressed button is replaced between the steps, so focus has to be moved.
  const pendingFocus = useRef('');

  useEffect(() => {
    if (pendingFocus.current) {
      choicesRef.current?.querySelector<HTMLElement>(`[data-time="${pendingFocus.current}"]`)?.focus();
      pendingFocus.current = '';
    }
  });

  function chooseHour(hour: string) {
    pendingFocus.current = hour;
    onPickHour(hour);
  }

  function returnToHours() {
    pendingFocus.current = pickedHour || '';
    onPickHour(null);
  }

  let step = 'hours';
  let groupLabel = `${label}: valitse tunti`;
  let choices = HOUR_CHOICES;
  let choose = chooseHour;
  // An hour is marked when the current time is within it.
  let isPressed = (hour: string) => value.slice(0, 3) === hour.slice(0, 3);
  let backButton = null;
  if (pickedHour !== null) {
    step = 'minutes';
    groupLabel = `${label}: valitse minuutit`;
    choices = MINUTE_CHOICES.map((minute) => `${pickedHour.slice(0, 2)}:${minute}`);
    choose = onChoose;
    isPressed = (time: string) => time === value;
    backButton = (
      <button type="button" className="visit-time__back" onClick={returnToHours}>
        <ChevronLeft aria-hidden="true" />
        Takaisin tunteihin
      </button>
    );
  }

  return (
    <>
      <div className="visit-time__hours" ref={choicesRef} role="group" aria-label={groupLabel} data-step={step}>
        {choices.map((time) => (
          <button
            type="button"
            key={time}
            data-time={time}
            className="visit-time__hour"
            aria-pressed={isPressed(time)}
            onClick={() => choose(time)}
          >
            {time}
          </button>
        ))}
      </div>
      {backButton}
    </>
  );
}
