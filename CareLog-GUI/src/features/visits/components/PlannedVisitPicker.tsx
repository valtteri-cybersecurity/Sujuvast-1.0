import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { CalendarDays, ChevronDown, ChevronUp, Circle, CircleCheck } from 'lucide-react';
import { Button } from '../../../components/Button';
import { StatusBanner } from '../../../components/StatusBanner';
import type { PlannedVisitSummary, VisitOptions } from '../../../types/visit';
import { completionFieldIds, describePlannedVisit, findPlannedVisit } from '../completionRules';
import { getVisitErrorMessage } from '../visitGateway';
import type { VisitErrorKind } from '../visitGateway';

const listId = completionFieldIds.visit;
const toggleId = `${listId}-toggle`;
const panelId = `${listId}-panel`;
const errorId = `${listId}-error`;

interface PlannedVisitPickerProps {
  /** A compact screen shows one control that opens the list over the form. */
  isCompact: boolean;
  visits: PlannedVisitSummary[] | null;
  loadError: VisitErrorKind | null;
  options: VisitOptions;
  selectedId: string;
  error?: string;
  onRetry: () => void;
  onSelect: (visit: PlannedVisitSummary) => void;
}

export function PlannedVisitPicker({
  isCompact,
  visits,
  loadError,
  options,
  selectedId,
  error,
  onRetry,
  onSelect,
}: PlannedVisitPickerProps) {
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const isExpanded = isCompact && isOpen;

  // The list closes when the user taps or moves focus elsewhere.
  useEffect(() => {
    if (!isExpanded) {
      return undefined;
    }
    function dismissOutside(event: Event) {
      if (!containerRef.current?.contains(event.target as Node)) {
        setIsOpen(false);
      }
    }
    document.addEventListener('pointerup', dismissOutside);
    document.addEventListener('focusin', dismissOutside);
    return () => {
      document.removeEventListener('pointerup', dismissOutside);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [isExpanded]);

  // The list opens below the control and scrolls inside when the screen is short.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    const toggle = toggleRef.current;
    if (!panel || !toggle) {
      return;
    }
    panel.style.maxHeight = '';
    if (!isExpanded) {
      return;
    }
    let lowest = window.innerHeight;
    const workspace = toggle.closest('.app-workspace');
    if (workspace) {
      lowest -= parseFloat(window.getComputedStyle(workspace).paddingBottom) || 0;
    }
    const room = lowest - toggle.getBoundingClientRect().bottom;
    panel.style.maxHeight = `${Math.max(room - 8, 160)}px`;
  }, [isExpanded]);

  function choose(visit: PlannedVisitSummary) {
    if (isCompact) {
      toggleRef.current?.focus();
      setIsOpen(false);
    }
    onSelect(visit);
  }

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape' && isExpanded) {
      event.preventDefault();
      toggleRef.current?.focus();
      setIsOpen(false);
    }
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

  if (loadError) {
    return (
      <div className="visit-picks__status">
        <StatusBanner variant="error" message={getVisitErrorMessage(loadError)} />
        <Button variant="secondary" onClick={onRetry}>
          Yritä uudelleen
        </Button>
        {errorMessage}
      </div>
    );
  }
  if (visits === null) {
    return <StatusBanner variant="loading" message="Ladataan suunniteltuja käyntejä…" />;
  }
  if (visits.length === 0) {
    return (
      <div className="visit-picks__status">
        <StatusBanner message="Merkittäviä suunniteltuja käyntejä ei ole." />
        {errorMessage}
      </div>
    );
  }

  const list = (
    <div id={listId} className="visit-picks" role="group" aria-label="Suunnitellut käynnit" aria-describedby={describedBy}>
      {visits.map((visit) => {
        const label = describePlannedVisit(visit, options);
        const isSelected = String(visit.id) === selectedId;
        let Mark = Circle;
        if (isSelected) {
          Mark = CircleCheck;
        }
        return (
          <button
            type="button"
            key={visit.id}
            className="visit-pick"
            aria-pressed={isSelected}
            onClick={() => choose(visit)}
          >
            <CalendarDays className="visit-pick__icon" aria-hidden="true" />
            <span className="visit-pick__text">
              <span className="visit-pick__title">{label.title}</span>
              <span className="visit-pick__meta">
                <span>{label.client}</span>
                <span className="visit-pick__separator" aria-hidden="true">
                  ·
                </span>
                <span>{label.when}</span>
              </span>
            </span>
            <Mark className="visit-pick__mark" aria-hidden="true" />
          </button>
        );
      })}
    </div>
  );

  if (!isCompact) {
    return (
      <div className="visit-picks__wrapper">
        {list}
        {errorMessage}
      </div>
    );
  }

  const selected = findPlannedVisit(visits, selectedId);
  let summary = <span className="visit-pick-menu__placeholder">Valitse käynti</span>;
  if (selected) {
    const label = describePlannedVisit(selected, options);
    summary = (
      <span className="visit-pick__text">
        <span className="sr-only">Käynti: </span>
        <span className="visit-pick__title">{label.title}</span>
        <span className="visit-pick__meta">
          <span>{label.client}</span>
          <span className="visit-pick__separator" aria-hidden="true">
            ·
          </span>
          <span>{label.when}</span>
        </span>
      </span>
    );
  }
  let ToggleIcon = ChevronDown;
  if (isExpanded) {
    ToggleIcon = ChevronUp;
  }

  return (
    <div className="visit-pick-menu" ref={containerRef} onKeyDown={handleKeyDown}>
      <button
        type="button"
        id={toggleId}
        ref={toggleRef}
        className="visit-control visit-pick-menu__toggle"
        aria-expanded={isExpanded}
        aria-controls={panelId}
        aria-describedby={describedBy}
        data-invalid={Boolean(error)}
        onClick={() => setIsOpen(!isExpanded)}
      >
        {summary}
        <ToggleIcon className="visit-pick-menu__chevron" aria-hidden="true" />
      </button>
      <div className="visit-pick-menu__panel" id={panelId} ref={panelRef} hidden={!isExpanded}>
        {list}
      </div>
      {errorMessage}
    </div>
  );
}
