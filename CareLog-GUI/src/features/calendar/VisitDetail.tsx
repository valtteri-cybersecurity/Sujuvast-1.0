import { CircleCheck, Copy, Pencil, Trash2, XCircle } from 'lucide-react';
import { Button } from '../../components/Button';
import { formatFinnishCurrency } from '../home/financialResult';
import { PRIORITY_CHOICES, formatDuration, formatPriceInput } from '../visits/visitRules';
import type { CalendarOptions, VisitDetailField, VisitRecord } from '../../types/visitRecord';
import { calculateTotals, canComplete, completedMinutes, findName, formatDistance } from './calendarRules';
import { clientLabel, dayLabel, serviceLabel, statusLabel, timeLabel } from './visitDisplay';
import type { VisitActions } from './visitDisplay';

interface VisitDetailProps {
  visit: VisitRecord;
  options: CalendarOptions;
  actions: VisitActions;
  today: string;
}

const UNAVAILABLE_TEXT = 'Ei saatavilla';

function isUnavailable(visit: VisitRecord, field: VisitDetailField): boolean {
  if (!visit.unavailableFields) {
    return false;
  }
  return visit.unavailableFields.includes(field);
}

function priorityLabel(priority: number | null): string {
  if (priority === null) {
    return UNAVAILABLE_TEXT;
  }
  for (const choice of PRIORITY_CHOICES) {
    if (choice.value === priority) {
      return choice.label;
    }
  }
  return String(priority);
}

/** Every field of one visit, with the actions its state allows. */
export function VisitDetail({ visit, options, actions, today }: VisitDetailProps) {
  const rows: { label: string; value: string }[] = [];
  let client = clientLabel(visit, options);
  const clientName = findName(options.clients, visit.clientId);
  if (clientName && clientName.archived) {
    client = `${client} (arkistoitu)`;
  }
  let service = serviceLabel(visit, options);
  const serviceName = findName(options.services, visit.serviceId);
  if (serviceName && serviceName.archived) {
    service = `${service} (arkistoitu)`;
  }
  rows.push({ label: 'Asiakas', value: client });
  rows.push({ label: 'Palvelu', value: service });
  rows.push({ label: 'Tila', value: statusLabel(visit) });
  rows.push({ label: 'Päivä', value: dayLabel(visit) });
  rows.push({ label: 'Aika', value: timeLabel(visit) });

  let minutes: number | null = visit.plannedDurationMinutes;
  if (visit.status === 'completed') {
    minutes = completedMinutes(visit);
  }
  let duration = 'Ei tiedossa';
  if (minutes !== null && minutes > 0) {
    duration = formatDuration(minutes);
  }
  rows.push({ label: 'Kesto', value: duration });

  let price = 'Ei hintaa';
  if (visit.price !== null) {
    price = `${formatPriceInput(visit.price)} €/h`;
  }
  rows.push({ label: 'Hinta', value: price });

  if (visit.status === 'completed') {
    const totals = calculateTotals([visit]);
    let distance = 'Ei kirjattu';
    if (visit.distanceKm !== null) {
      distance = formatDistance(totals.completedDistance);
    }
    rows.push({ label: 'Kilometrit', value: distance });
    let expenses = 'Ei tiedossa';
    if (visit.expensesCents !== null) {
      expenses = formatFinnishCurrency(visit.expensesCents);
    }
    rows.push({ label: 'Kulut', value: expenses });
    rows.push({ label: 'Tulo', value: formatFinnishCurrency(totals.incomeCents) });
    rows.push({ label: 'Tulos', value: formatFinnishCurrency(totals.resultCents) });
  } else {
    rows.push({ label: 'Kiireellisyys', value: priorityLabel(visit.priority) });
  }
  // A field the data source did not give is shown as not available, never left out as empty.
  if (isUnavailable(visit, 'description')) {
    rows.push({ label: 'Työn kuvaus', value: UNAVAILABLE_TEXT });
  } else if (visit.description) {
    rows.push({ label: 'Työn kuvaus', value: visit.description });
  }
  if (isUnavailable(visit, 'note')) {
    rows.push({ label: 'Muistiinpanot', value: UNAVAILABLE_TEXT });
  } else if (visit.note) {
    rows.push({ label: 'Muistiinpanot', value: visit.note });
  }

  let editButton = null;
  const edit = actions.edit;
  if (edit && visit.status === 'planned') {
    editButton = (
      <Button variant="secondary" icon={Pencil} onClick={() => edit(visit)}>
        Muokkaa
      </Button>
    );
  } else if (edit && visit.status === 'completed') {
    editButton = (
      <Button variant="secondary" icon={Pencil} onClick={() => edit(visit)}>
        Täydennä tietoja
      </Button>
    );
  }
  let completeButton = null;
  if (canComplete(visit, today)) {
    completeButton = (
      <Button icon={CircleCheck} onClick={() => actions.complete(visit)}>
        Merkitse toteutuneeksi
      </Button>
    );
  }
  let cancelButton = null;
  const cancel = actions.cancel;
  if (cancel && visit.status === 'planned') {
    cancelButton = (
      <Button variant="secondary" icon={XCircle} onClick={() => cancel(visit)}>
        Peru käynti
      </Button>
    );
  }
  let removeButton = null;
  const remove = actions.remove;
  if (remove) {
    removeButton = (
      <Button variant="secondary" icon={Trash2} onClick={() => remove(visit)}>
        Poista
      </Button>
    );
  }

  return (
    <div className="calendar-detail">
      <dl className="calendar-detail__fields">
        {rows.map((row) => (
          <div key={row.label} className="calendar-detail__row">
            <dt>{row.label}</dt>
            <dd>{row.value}</dd>
          </div>
        ))}
      </dl>
      <div className="calendar-detail__actions">
        {completeButton}
        {editButton}
        <Button variant="secondary" icon={Copy} onClick={() => actions.copy(visit)}>
          Kopioi uudeksi
        </Button>
        {cancelButton}
        {removeButton}
      </div>
    </div>
  );
}
