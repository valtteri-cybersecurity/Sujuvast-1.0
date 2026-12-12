import { ChevronDown, ChevronUp, RotateCcw } from 'lucide-react';
import { formatFinnishCurrency } from '../home/financialResult';
import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { calculateTotals, formatDistance, formatMinutes, groupVisits } from './calendarRules';
import type { GroupBy, VisitGroup } from './calendarRules';
import { VisitCard } from './VisitCard';
import type { VisitActions } from './visitDisplay';

interface SearchResultsProps {
  /** Every matching visit of the data source, not only of the browsed period. */
  visits: VisitRecord[];
  options: CalendarOptions;
  actions: VisitActions;
  groupBy: GroupBy;
  openGroups: number[];
  onGroupByChange: (groupBy: GroupBy) => void;
  onToggleGroup: (id: number) => void;
  onClear: () => void;
}

function visitCountText(count: number): string {
  if (count === 1) {
    return '1 käynti';
  }
  return `${count} käyntiä`;
}

interface FigureProps {
  label: string;
  value: string;
}

function Figure({ label, value }: FigureProps) {
  return (
    <div className="calendar-results__figure">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function groupDetail(group: VisitGroup): string {
  const parts = [visitCountText(group.totals.visitCount)];
  if (group.totals.completedCount > 0) {
    parts.push(`toteutunut ${group.totals.completedCount}`);
  }
  if (group.totals.plannedCount > 0) {
    parts.push(`suunniteltu ${group.totals.plannedCount}`);
  }
  if (group.totals.cancelledCount > 0) {
    parts.push(`peruttu ${group.totals.cancelledCount}`);
  }
  return parts.join(' · ');
}

/**
 * The visits that match the search, with totals of the whole result and groups by client or
 * service. The groups are formed by id, so two clients with the same name stay apart.
 */
export function SearchResults({
  visits,
  options,
  actions,
  groupBy,
  openGroups,
  onGroupByChange,
  onToggleGroup,
  onClear,
}: SearchResultsProps) {
  const totals = calculateTotals(visits);
  const heading = (
    <h2 id="calendar-results-heading" className="calendar-results__title">
      {`Hakutulokset (${totals.visitCount})`}
    </h2>
  );

  if (visits.length === 0) {
    return (
      <section className="calendar-results" aria-labelledby="calendar-results-heading">
        {heading}
        <div className="calendar-results__empty">
          <p>Hakuehtoja vastaavia käyntejä ei löytynyt.</p>
          <button type="button" className="calendar-text-button" onClick={onClear}>
            <RotateCcw aria-hidden="true" />
            <span>Tyhjennä hakuehdot</span>
          </button>
        </div>
      </section>
    );
  }

  const groups = groupVisits(visits, groupBy, options);
  let groupLabel = 'asiakkaittain';
  if (groupBy === 'service') {
    groupLabel = 'palveluittain';
  }

  return (
    <section className="calendar-results" aria-labelledby="calendar-results-heading">
      {heading}
      <dl className="calendar-results__summary" aria-label="Hakutulosten yhteenveto">
        <Figure label="Löytyi" value={visitCountText(totals.visitCount)} />
        <Figure label="Eri asiakkaita" value={String(totals.clientCount)} />
        <Figure label="Toteutuneet" value={String(totals.completedCount)} />
        <Figure label="Suunnitellut" value={String(totals.plannedCount)} />
        <Figure label="Työaika" value={formatMinutes(totals.completedMinutes)} />
        <Figure label="Kilometrit" value={formatDistance(totals.completedDistance)} />
        <Figure label="Tulo" value={formatFinnishCurrency(totals.incomeCents)} />
        <Figure label="Tulos" value={formatFinnishCurrency(totals.resultCents)} />
      </dl>
      <div className="calendar-results__grouping" role="group" aria-label="Ryhmittely">
        <span className="calendar-results__grouping-label">Ryhmittely</span>
        <button
          type="button"
          className="calendar-toggle__button"
          aria-pressed={groupBy === 'client'}
          onClick={() => onGroupByChange('client')}
        >
          Asiakas
        </button>
        <button
          type="button"
          className="calendar-toggle__button"
          aria-pressed={groupBy === 'service'}
          onClick={() => onGroupByChange('service')}
        >
          Palvelu
        </button>
      </div>
      <ul className="calendar-results__groups" aria-label={`Käynnit ${groupLabel}`}>
        {groups.map((group) => {
          const isOpen = openGroups.includes(group.id);
          let Icon = ChevronDown;
          if (isOpen) {
            Icon = ChevronUp;
          }
          let archived = null;
          if (group.archived) {
            archived = <span className="name-combobox__archived">arkistoitu</span>;
          }
          const panelId = `calendar-group-${groupBy}-${group.id}`;
          let list = null;
          if (isOpen) {
            list = (
              <div id={panelId} className="calendar-results__visits">
                {group.visits.map((visit) => (
                  <VisitCard key={visit.id} visit={visit} options={options} actions={actions} showDay />
                ))}
              </div>
            );
          }
          return (
            <li key={group.id} className="calendar-results__group">
              <button
                type="button"
                className="calendar-results__group-toggle"
                aria-expanded={isOpen}
                aria-controls={panelId}
                onClick={() => onToggleGroup(group.id)}
              >
                <span className="calendar-results__group-name">
                  {group.name}
                  {archived}
                </span>
                <span className="calendar-results__group-detail">{groupDetail(group)}</span>
                <span className="calendar-results__group-figures">
                  <span>{formatMinutes(group.totals.completedMinutes)}</span>
                  <span>{`Tulos ${formatFinnishCurrency(group.totals.resultCents)}`}</span>
                </span>
                <Icon aria-hidden="true" />
              </button>
              {list}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
