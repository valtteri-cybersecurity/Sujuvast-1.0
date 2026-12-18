import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { ChevronDown, ChevronUp, Clock3 } from 'lucide-react';
import { useCompactLayout } from '../../../hooks/useCompactLayout';
import { TimeChoices } from './TimeChoices';
import { TypedTime } from './TypedTime';

interface TimeFieldProps {
  id: string;
  label: string;
  value: string;
  error?: string;
  initiallyOpen?: boolean;
  onChange: (value: string) => void;
}

/**
 * Chooses a time in two steps, the hour and then the minutes, or by typing it; a typed
 * time may be any time of the day. The logic is the same everywhere: the desktop layout
 * shows the choices inside the form, and a compact screen shows them as a drop-down over
 * it, with the typed time in the field's own row so that the drop-down stays small.
 */
export function TimeField({ id, label, value, error, initiallyOpen = false, onChange }: TimeFieldProps) {
  const isCompact = useCompactLayout();
  const [openChoice, setOpenChoice] = useState<boolean | null>(null);
  const [pickedHour, setPickedHour] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const panelId = `${id}-panel`;
  const errorId = `${id}-error`;

  // Until the user toggles the field, a compact screen keeps it closed.
  let isExpanded = initiallyOpen && !isCompact;
  if (openChoice !== null) {
    isExpanded = openChoice;
  }
  // An error opens the inline panel. A drop-down would cover the form, so it stays closed.
  if (error && !isCompact) {
    isExpanded = true;
  }

  // A drop-down closes when the user taps or moves focus elsewhere.
  useEffect(() => {
    if (!isCompact || !isExpanded) {
      return undefined;
    }
    function dismissOutside(event: Event) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setPickedHour(null);
        setOpenChoice(false);
      }
    }
    document.addEventListener('pointerup', dismissOutside);
    document.addEventListener('focusin', dismissOutside);
    return () => {
      document.removeEventListener('pointerup', dismissOutside);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [isCompact, isExpanded]);

  // Chosen when the drop-down opens: below the field if it fits, otherwise above it.
  // It scrolls inside if neither has enough room.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    const toggle = toggleRef.current;
    if (!panel || !toggle) {
      return;
    }
    panel.style.maxHeight = '';
    delete panel.dataset.opens;
    if (!isCompact || !isExpanded) {
      return;
    }
    // The workspace reserves the bottom of the screen: the safe area and any fixed bar.
    let lowest = window.innerHeight;
    const workspace = toggle.closest('.app-workspace');
    if (workspace) {
      lowest -= parseFloat(window.getComputedStyle(workspace).paddingBottom) || 0;
    }
    let highest = 0;
    const headerBottom = document.querySelector('.mobile-header')?.getBoundingClientRect().bottom;
    if (headerBottom && headerBottom > 0) {
      highest = headerBottom;
    }
    const field = toggle.getBoundingClientRect();
    let room = lowest - field.bottom;
    if (panel.scrollHeight > room && field.top - highest > room) {
      panel.dataset.opens = 'up';
      room = field.top - highest;
    }
    panel.style.maxHeight = `${Math.max(room - 8, 0)}px`;
  }, [isCompact, isExpanded]);

  function close() {
    setPickedHour(null);
    setOpenChoice(false);
  }

  function toggle() {
    setPickedHour(null);
    setOpenChoice(!isExpanded);
  }

  // The value changes only when the minutes are chosen.
  function chooseMinute(time: string) {
    // Focus first: leaving the typed input must not overwrite the chosen time.
    toggleRef.current?.focus();
    onChange(time);
    close();
  }

  function typeTime(typed: string) {
    setPickedHour(null);
    // The panel may be open only because of an error, which typing clears.
    setOpenChoice(true);
    onChange(typed);
  }

  function confirmTyped() {
    toggleRef.current?.focus();
    close();
  }

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape' && isExpanded) {
      event.preventDefault();
      toggleRef.current?.focus();
      close();
    }
  }

  let ToggleIcon = ChevronDown;
  if (isExpanded) {
    ToggleIcon = ChevronUp;
  }

  let describedBy: string | undefined;
  let errorMessage = null;
  if (error) {
    describedBy = errorId;
    errorMessage = (
      <p className="form-field__error" id={errorId} role="alert">
        {error}
      </p>
    );
  }

  // Without a visible name in the compact row, the empty field shows the format instead of an example.
  let typedPlaceholder = '09:00';
  if (isCompact) {
    typedPlaceholder = 'tt:mm';
  }
  const typedField = (
    <TypedTime
      id={id}
      label={label}
      value={value}
      hidden={!isExpanded}
      invalid={Boolean(error)}
      describedBy={describedBy}
      placeholder={typedPlaceholder}
      onType={typeTime}
      onChange={onChange}
      confirmOnEnter={isCompact}
      onConfirm={confirmTyped}
    />
  );

  // A compact drop-down keeps the typed time in the field's row; the desktop panel shows it first.
  let headTyped = null;
  let panelTyped = null;
  if (isCompact) {
    headTyped = typedField;
  } else {
    panelTyped = typedField;
  }

  return (
    <div className="visit-time" ref={containerRef} data-open={isExpanded} onKeyDown={handleKeyDown}>
      <div className="visit-time__head">
        <button
          type="button"
          id={`${id}-toggle`}
          ref={toggleRef}
          className="visit-time__toggle"
          aria-expanded={isExpanded}
          aria-controls={panelId}
          aria-describedby={describedBy}
          data-invalid={Boolean(error)}
          onClick={toggle}
        >
          <Clock3 aria-hidden="true" />
          <span className="visit-time__label">{label}</span>
          <span className="visit-time__value">{value || '--:--'}</span>
          <ToggleIcon aria-hidden="true" />
        </button>
        {headTyped}
      </div>
      <div className="visit-time__panel" id={panelId} ref={panelRef} hidden={!isExpanded}>
        {panelTyped}
        <TimeChoices label={label} value={value} pickedHour={pickedHour} onPickHour={setPickedHour} onChoose={chooseMinute} />
      </div>
      {errorMessage}
    </div>
  );
}
