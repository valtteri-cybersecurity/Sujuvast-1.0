import { Copy, Pencil, Trash2, XCircle } from 'lucide-react';
import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { clientLabel, dayLabel, serviceLabel, statusLabel, timeLabel, visitName } from './visitDisplay';
import type { VisitActions } from './visitDisplay';

interface VisitCardProps {
  visit: VisitRecord;
  options: CalendarOptions;
  actions: VisitActions;
  /** The results and the week-only strip show the day too. */
  showDay?: boolean;
}

/**
 * One visit: time, client, service and state, opened for details by a click, with icon buttons
 * to edit, copy and delete it. A cancelled visit cannot be edited; without delete, a planned
 * visit offers cancelling instead.
 */
export function VisitCard({ visit, options, actions, showDay = false }: VisitCardProps) {
  const name = visitName(visit, options);

  let dayLine = null;
  if (showDay) {
    dayLine = <span className="calendar-visit__day">{dayLabel(visit)}</span>;
  }

  let editButton = null;
  const edit = actions.edit;
  if (edit && visit.status !== 'cancelled') {
    editButton = (
      <button
        type="button"
        className="calendar-icon-button"
        aria-label={`Muokkaa: ${name}`}
        title="Muokkaa"
        onClick={() => edit(visit)}
      >
        <Pencil aria-hidden="true" />
      </button>
    );
  }

  let removeButton = null;
  const remove = actions.remove;
  const cancel = actions.cancel;
  if (remove) {
    removeButton = (
      <button
        type="button"
        className="calendar-icon-button"
        aria-label={`Poista: ${name}`}
        title="Poista"
        onClick={() => remove(visit)}
      >
        <Trash2 aria-hidden="true" />
      </button>
    );
  } else if (cancel && visit.status === 'planned') {
    removeButton = (
      <button
        type="button"
        className="calendar-icon-button"
        aria-label={`Peru: ${name}`}
        title="Peru käynti"
        onClick={() => cancel(visit)}
      >
        <XCircle aria-hidden="true" />
      </button>
    );
  }

  return (
    <article className={`calendar-visit calendar-visit--${visit.status}`} aria-label={name}>
      <button type="button" className="calendar-visit__main" onClick={() => actions.open(visit)}>
        {dayLine}
        <span className="calendar-visit__time">{timeLabel(visit)}</span>
        <span className="calendar-visit__client">{clientLabel(visit, options)}</span>
        <span className="calendar-visit__service">{serviceLabel(visit, options)}</span>
        <span className="calendar-visit__status">{statusLabel(visit)}</span>
      </button>
      <div className="calendar-visit__actions">
        {editButton}
        <button
          type="button"
          className="calendar-icon-button"
          aria-label={`Kopioi: ${name}`}
          title="Kopioi uudeksi käynniksi"
          onClick={() => actions.copy(visit)}
        >
          <Copy aria-hidden="true" />
        </button>
        {removeButton}
      </div>
    </article>
  );
}
