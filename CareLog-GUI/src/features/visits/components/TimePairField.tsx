import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent, RefObject } from 'react';
import { ChevronDown, ChevronUp, Clock3 } from 'lucide-react';
import { useCompactLayout } from '../../../hooks/useCompactLayout';
import { TimeChoices } from './TimeChoices';
import { TypedTime } from './TypedTime';

type TimeTarget = 'start' | 'end';

export interface TimePairPart {
  id: string;
  label: string;
  value: string;
  error?: string;
  onChange: (value: string) => void;
}

interface TimePairFieldProps {
  /** The id of the shared choices; each time keeps its own id. */
  id: string;
  start: TimePairPart;
  end: TimePairPart;
}

/**
 * The start and the end of a planned visit with one shared set of time choices. Choosing a
 * field points the choices at it, and both the field and the choices show which time is
 * being chosen. A wide screen opens with the start being chosen and shows the choices inside
 * the form; a compact screen keeps them closed until needed and shows them over the form.
 * The steps of choosing and typing a time are the same as in every other time field.
 */
export function TimePairField({ id, start, end }: TimePairFieldProps) {
  const isCompact = useCompactLayout();
  // undefined until the user opens or closes the choices; null when they closed them.
  const [chosen, setChosen] = useState<TimeTarget | null | undefined>(undefined);
  const [pickedHour, setPickedHour] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const startToggleRef = useRef<HTMLButtonElement>(null);
  const endToggleRef = useRef<HTMLButtonElement>(null);
  const panelId = `${id}-panel`;

  // A new error on a wide screen points the choices at the first time with a new error.
  const hasStartError = Boolean(start.error);
  const hasEndError = Boolean(end.error);
  const [seenErrors, setSeenErrors] = useState({ start: hasStartError, end: hasEndError });
  if (seenErrors.start !== hasStartError || seenErrors.end !== hasEndError) {
    setSeenErrors({ start: hasStartError, end: hasEndError });
    if (!isCompact) {
      if (hasStartError && !seenErrors.start) {
        setChosen('start');
        setPickedHour(null);
      } else if (hasEndError && !seenErrors.end) {
        setChosen('end');
        setPickedHour(null);
      }
    }
  }

  let target: TimeTarget | null = null;
  if (chosen === undefined) {
    if (!isCompact) {
      target = 'start';
    }
  } else {
    target = chosen;
  }
  // An error opens the choices on a wide screen. A drop-down would cover the form, so it stays closed.
  if (target === null && !isCompact) {
    if (hasStartError) {
      target = 'start';
    } else if (hasEndError) {
      target = 'end';
    }
  }

  // A drop-down closes when the user taps or moves focus outside the two times and their choices.
  useEffect(() => {
    if (!isCompact || target === null) {
      return undefined;
    }
    function dismissOutside(event: Event) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setPickedHour(null);
        setChosen(null);
      }
    }
    document.addEventListener('pointerup', dismissOutside);
    document.addEventListener('focusin', dismissOutside);
    return () => {
      document.removeEventListener('pointerup', dismissOutside);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [isCompact, target]);

  // Chosen when the drop-down opens: below the times if it fits, otherwise above them.
  // It scrolls inside if neither has enough room.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    const anchor = containerRef.current;
    if (!panel || !anchor) {
      return;
    }
    panel.style.maxHeight = '';
    delete panel.dataset.opens;
    if (!isCompact || target === null) {
      return;
    }
    // The workspace reserves the bottom of the screen: the safe area and any fixed bar.
    let lowest = window.innerHeight;
    const workspace = anchor.closest('.app-workspace');
    if (workspace) {
      lowest -= parseFloat(window.getComputedStyle(workspace).paddingBottom) || 0;
    }
    let highest = 0;
    const headerBottom = document.querySelector('.mobile-header')?.getBoundingClientRect().bottom;
    if (headerBottom && headerBottom > 0) {
      highest = headerBottom;
    }
    const times = anchor.getBoundingClientRect();
    let room = lowest - times.bottom;
    if (panel.scrollHeight > room && times.top - highest > room) {
      panel.dataset.opens = 'up';
      room = times.top - highest;
    }
    panel.style.maxHeight = `${Math.max(room - 8, 0)}px`;
  }, [isCompact, target]);

  function partOf(which: TimeTarget): TimePairPart {
    if (which === 'start') {
      return start;
    }
    return end;
  }

  function toggleRefOf(which: TimeTarget): RefObject<HTMLButtonElement | null> {
    if (which === 'start') {
      return startToggleRef;
    }
    return endToggleRef;
  }

  function close() {
    setPickedHour(null);
    setChosen(null);
  }

  // The field being chosen closes the choices; the other field takes them over.
  function toggle(which: TimeTarget) {
    setPickedHour(null);
    if (target === which) {
      setChosen(null);
    } else {
      setChosen(which);
    }
  }

  // The value changes only when the minutes are chosen.
  function chooseMinute(time: string) {
    if (target === null) {
      return;
    }
    // Focus first: leaving the typed input must not overwrite the chosen time.
    toggleRefOf(target).current?.focus();
    partOf(target).onChange(time);
    close();
  }

  function typeTime(which: TimeTarget, typed: string) {
    setPickedHour(null);
    // The choices may be open only because of an error, which typing clears.
    setChosen(which);
    partOf(which).onChange(typed);
  }

  function confirmTyped() {
    if (target !== null) {
      toggleRefOf(target).current?.focus();
    }
    close();
  }

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape' && target !== null) {
      event.preventDefault();
      toggleRefOf(target).current?.focus();
      close();
    }
  }

  function errorIdOf(part: TimePairPart): string | undefined {
    if (part.error) {
      return `${part.id}-error`;
    }
    return undefined;
  }

  function renderField(which: TimeTarget, toggleRef: RefObject<HTMLButtonElement | null>) {
    const part = partOf(which);
    const isActive = target === which;
    const describedBy = errorIdOf(part);
    let errorMessage = null;
    if (part.error) {
      errorMessage = (
        <p className="form-field__error" id={describedBy} role="alert">
          {part.error}
        </p>
      );
    }
    let ToggleIcon = ChevronDown;
    if (isActive) {
      ToggleIcon = ChevronUp;
    }
    return (
      <div className={`visit-time visit-times__field visit-times__field--${which}`} data-active={isActive}>
        <div className="visit-time__head">
          <button
            type="button"
            id={`${part.id}-toggle`}
            ref={toggleRef}
            className="visit-time__toggle"
            aria-expanded={isActive}
            aria-controls={panelId}
            aria-describedby={describedBy}
            data-invalid={Boolean(part.error)}
            onClick={() => toggle(which)}
          >
            <Clock3 aria-hidden="true" />
            <span className="visit-time__label">{part.label}</span>
            <span className="visit-time__value">{part.value || '--:--'}</span>
            <ToggleIcon aria-hidden="true" />
          </button>
        </div>
        {errorMessage}
      </div>
    );
  }

  // Without a visible name in the compact row, the empty field shows the format instead of an example.
  let typedPlaceholder = '09:00';
  if (isCompact) {
    typedPlaceholder = 'tt:mm';
  }

  function renderTyped(which: TimeTarget) {
    const part = partOf(which);
    return (
      <TypedTime
        id={part.id}
        label={part.label}
        value={part.value}
        hidden={target !== which}
        invalid={Boolean(part.error)}
        describedBy={errorIdOf(part)}
        placeholder={typedPlaceholder}
        onType={(typed) => typeTime(which, typed)}
        onChange={part.onChange}
        confirmOnEnter={isCompact}
        onConfirm={confirmTyped}
      />
    );
  }

  // The choices keep their place while closed, so that there is only ever one set of them.
  let shown: TimeTarget = 'start';
  let targetName = '';
  if (target !== null) {
    shown = target;
    targetName = target;
  }
  const shownPart = partOf(shown);

  return (
    <div className="visit-times" ref={containerRef} data-target={targetName} onKeyDown={handleKeyDown}>
      {renderField('start', startToggleRef)}
      {renderField('end', endToggleRef)}
      <div
        className="visit-time__panel visit-times__panel"
        id={panelId}
        ref={panelRef}
        hidden={target === null}
        data-target={shown}
      >
        <div className="visit-times__entry">
          <p className="visit-times__target" aria-hidden="true">
            {shownPart.label}
          </p>
          {renderTyped('start')}
          {renderTyped('end')}
        </div>
        <div className="visit-times__choices">
          <TimeChoices
            key={shown}
            label={shownPart.label}
            value={shownPart.value}
            pickedHour={pickedHour}
            onPickHour={setPickedHour}
            onChoose={chooseMinute}
          />
        </div>
      </div>
    </div>
  );
}
