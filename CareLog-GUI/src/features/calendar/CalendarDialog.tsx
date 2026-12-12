import { useEffect, useId, useRef } from 'react';
import type { ReactNode } from 'react';
import { X } from 'lucide-react';

interface CalendarDialogProps {
  title: string;
  /** A short line below the title, for example the number of visits. */
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  /** alert: a confirmation that needs an answer. */
  role?: 'dialog' | 'alertdialog';
  /** The id of the text that explains the question, read out with the title. */
  describedBy?: string;
}

const FOCUSABLE = 'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * A modal panel over the calendar. The focus stays inside it, Escape closes it and the focus
 * returns to where it was, or to the main area when that element is gone.
 */
export function CalendarDialog({ title, subtitle = '', onClose, children, role = 'dialog', describedBy }: CalendarDialogProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);

  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previouslyFocused = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const panel = panelRef.current;
    if (panel) {
      const first = panel.querySelector<HTMLElement>(FOCUSABLE);
      if (first) {
        first.focus();
      }
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== 'Tab' || !panelRef.current) {
        return;
      }
      const focusable = panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE);
      if (focusable.length === 0) {
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const inside = panelRef.current.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = previousOverflow;
      if (previouslyFocused && previouslyFocused.isConnected && previouslyFocused !== document.body) {
        previouslyFocused.focus();
      } else {
        document.getElementById('main-content')?.focus();
      }
    };
  }, []);

  let subtitleElement = null;
  if (subtitle) {
    subtitleElement = <p className="calendar-dialog__subtitle">{subtitle}</p>;
  }

  return (
    <div className="calendar-dialog-layer">
      <div className="calendar-dialog__backdrop" aria-hidden="true" onClick={onClose} />
      <div ref={panelRef} className="calendar-dialog" role={role} aria-modal="true" aria-labelledby={titleId} aria-describedby={describedBy}>
        <div className="calendar-dialog__header">
          <div>
            <h2 id={titleId} className="calendar-dialog__title">
              {title}
            </h2>
            {subtitleElement}
          </div>
          <button type="button" className="calendar-icon-button" aria-label="Sulje" onClick={onClose}>
            <X aria-hidden="true" />
          </button>
        </div>
        <div className="calendar-dialog__body">{children}</div>
      </div>
    </div>
  );
}
