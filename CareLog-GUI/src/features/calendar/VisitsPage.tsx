import { useEffect, useRef, useState } from 'react';
import { Calendar, CalendarDays, CalendarRange, Search } from 'lucide-react';
import { useNavigate, useOutletContext, useSearchParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import { visitsSectionLabel } from '../../config/terminology';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import type { LayoutOutletContext } from '../../types/navigation';
import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { errorKindOf, getVisitErrorMessage } from '../visits/visitGateway';
import { addDays, dateInVisitZone } from '../visits/visitTime';
import {
  addMonths,
  firstOfMonth,
  formatDateRange,
  formatMonthTitle,
  formatWeekTitle,
  formatWeekdayDate,
  lastOfMonth,
  monthOf,
  weekDays,
  weekStartOf,
} from './calendarDates';
import type { VisitCalendarGateway } from './calendarGateway';
import { loadRangeOf } from './calendarRange';
import { YearView } from './YearView';
import {
  calculateTotals,
  countCriteria,
  createEmptyCriteria,
  searchVisits,
  visitDay,
  visitsInPeriod,
  visitsOnDay,
} from './calendarRules';
import type { GroupBy, SearchCriteria } from './calendarRules';
import { readCalendarState, visitFormLink, writeCalendarState } from './calendarState';
import type { CalendarState, CalendarView } from './calendarState';
import { CalendarDialog } from './CalendarDialog';
import { MonthView } from './MonthView';
import { PeriodNavigation } from './PeriodNavigation';
import { PeriodSummary } from './PeriodSummary';
import { SearchFilters } from './SearchFilters';
import { SearchResults } from './SearchResults';
import { useCalendarData } from './useCalendarData';
import { VisitCard } from './VisitCard';
import { VisitDetail } from './VisitDetail';
import { visitName } from './visitDisplay';
import type { VisitActions } from './visitDisplay';
import { WeekView } from './WeekView';

interface PendingChange {
  kind: 'cancel' | 'delete';
  visit: VisitRecord;
}

interface ViewToggleProps {
  /** Null while search results replace the calendar. */
  view: CalendarView | null;
  onSelect: (view: CalendarView) => void;
}

function ViewToggle({ view, onSelect }: ViewToggleProps) {
  return (
    <div className="calendar-toggle" role="group" aria-label="Näkymä">
      <button
        type="button"
        className="calendar-toggle__button"
        aria-pressed={view === 'week'}
        onClick={() => onSelect('week')}
      >
        <CalendarDays aria-hidden="true" />
        <span>Viikko</span>
      </button>
      <button
        type="button"
        className="calendar-toggle__button"
        aria-pressed={view === 'month'}
        onClick={() => onSelect('month')}
      >
        <CalendarRange aria-hidden="true" />
        <span>Kuukausi</span>
      </button>
      <button
        type="button"
        className="calendar-toggle__button"
        aria-pressed={view === 'year'}
        onClick={() => onSelect('year')}
      >
        <Calendar aria-hidden="true" />
        <span>Vuosi</span>
      </button>
    </div>
  );
}

/** How many past years a source that loads by period offers, as its visits are not all known. */
const PAST_YEAR_CHOICES = 10;

/** The years a year menu offers: from the oldest visit to the newest, today's year included. */
function yearChoices(visits: VisitRecord[], today: string, anchor: string, loadsEveryVisit: boolean): number[] {
  let lowest = Math.min(Number(today.slice(0, 4)), Number(anchor.slice(0, 4)));
  if (!loadsEveryVisit) {
    lowest = Math.min(lowest, Number(today.slice(0, 4)) - PAST_YEAR_CHOICES);
  }
  let highest = Math.max(Number(today.slice(0, 4)), Number(anchor.slice(0, 4))) + 1;
  for (const visit of visits) {
    const day = visitDay(visit);
    if (day) {
      lowest = Math.min(lowest, Number(day.slice(0, 4)));
      highest = Math.max(highest, Number(day.slice(0, 4)));
    }
  }
  const years: number[] = [];
  for (let year = highest; year >= lowest; year -= 1) {
    years.push(year);
  }
  return years;
}

function countText(count: number): string {
  if (count === 1) {
    return '1 käynti';
  }
  return `${count} käyntiä`;
}

interface VisitsPageProps {
  gateway: VisitCalendarGateway;
}

/**
 * Käynnit: the week and month calendar of every visit and the visit search. The state lives in
 * the address; the visit forms of Luo käynti are used to add, edit, copy and complete visits.
 */
export function VisitsPage({ gateway }: VisitsPageProps) {
  const { notify } = useOutletContext<LayoutOutletContext>();
  const navigate = useNavigate();
  const isCompact = useCompactLayout();
  const [params, setParams] = useSearchParams();
  const [pending, setPending] = useState<PendingChange | null>(null);
  const [pendingError, setPendingError] = useState('');
  const [isChanging, setIsChanging] = useState(false);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const today = dateInVisitZone(new Date());
  const state = readCalendarState(params, today);
  // Only the days of the shown view are loaded from a source that loads by period.
  const loadRange = loadRangeOf(state, today);
  const { visits: loadedVisits, options, errorKind, reload } = useCalendarData(gateway, {
    from: loadRange.from,
    to: loadRange.to,
  });
  const title = visitsSectionLabel();

  // The router commits an address change in a transition, so a second change can come before
  // the first one is rendered. Every change starts from the address written last, so none is lost.
  const latestParams = useRef(params);
  useEffect(() => {
    latestParams.current = params;
  }, [params]);

  function currentState(): CalendarState {
    return readCalendarState(latestParams.current, today);
  }

  function update(changes: Partial<CalendarState>) {
    const next: CalendarState = { ...currentState(), ...changes };
    const written = writeCalendarState(next, today);
    latestParams.current = written;
    setParams(written);
  }

  function selectView(view: CalendarView) {
    // Choosing a calendar view leaves the search and shows that view.
    update({ view, day: null, criteria: createEmptyCriteria(), openGroups: [] });
  }

  function changeCriteria(changes: Partial<SearchCriteria>) {
    const criteria: SearchCriteria = { ...currentState().criteria, ...changes };
    update({ criteria, openGroups: [], visitId: null });
  }

  function clearCriteria() {
    update({ criteria: createEmptyCriteria(), openGroups: [], groupBy: 'client' });
  }

  function openForm(changes: Record<string, string>) {
    notify('');
    navigate(visitFormLink(changes, latestParams.current));
  }

  const actions: VisitActions = {
    open: (visit) => update({ visitId: visit.id }),
    edit: null,
    copy: (visit) => openForm({ tila: 'laaja', kopioi: String(visit.id) }),
    complete: (visit) => openForm({ tila: 'toteutunut', kaynti: String(visit.id) }),
    cancel: null,
    remove: null,
  };
  // Editing and cancelling are offered only when the data source can save them.
  if (gateway.updateVisit) {
    actions.edit = (visit) => {
      if (visit.status === 'completed') {
        openForm({ tila: 'toteutunut', muokkaa: String(visit.id) });
      } else {
        openForm({ tila: 'laaja', muokkaa: String(visit.id) });
      }
    };
  }
  if (gateway.cancelVisit) {
    actions.cancel = (visit) => {
      setPendingError('');
      setPending({ kind: 'cancel', visit });
    };
  }
  if (gateway.deleteVisit) {
    actions.remove = (visit) => {
      setPendingError('');
      setPending({ kind: 'delete', visit });
    };
  }

  async function confirmPending() {
    if (!pending || isChanging) {
      return;
    }
    setIsChanging(true);
    setPendingError('');
    try {
      if (pending.kind === 'cancel' && gateway.cancelVisit) {
        await gateway.cancelVisit(pending.visit.id);
        notify('Käynti peruttu.');
      } else if (pending.kind === 'delete' && gateway.deleteVisit) {
        await gateway.deleteVisit(pending.visit.id);
        notify('Käynti poistettu esikatselusta.');
        if (state.visitId === pending.visit.id) {
          update({ visitId: null });
        }
      }
      setPending(null);
      reload();
    } catch (error) {
      setPendingError(getVisitErrorMessage(errorKindOf(error)));
    } finally {
      setIsChanging(false);
    }
  }

  const monday = weekStartOf(state.anchor);
  const month = monthOf(state.anchor);
  let periodFrom = monday;
  let periodTo = addDays(monday, 6);
  let periodTitle = formatWeekTitle(monday);
  let isCurrentPeriod = monday === weekStartOf(today);
  let summaryTitle = 'Viikon yhteenveto';
  if (state.view === 'month') {
    periodFrom = firstOfMonth(month);
    periodTo = lastOfMonth(month);
    periodTitle = formatMonthTitle(month);
    isCurrentPeriod = month === monthOf(today);
    summaryTitle = 'Kuukauden yhteenveto';
  } else if (state.view === 'year') {
    const year = state.anchor.slice(0, 4);
    periodFrom = `${year}-01-01`;
    periodTo = `${year}-12-31`;
    periodTitle = `Vuosi ${Number(year)}`;
    isCurrentPeriod = year === today.slice(0, 4);
    summaryTitle = 'Vuoden yhteenveto';
  }

  function movePeriod(step: number) {
    const current = currentState();
    if (current.view === 'month') {
      update({ anchor: firstOfMonth(addMonths(monthOf(current.anchor), step)), day: null });
    } else if (current.view === 'year') {
      const year = Number(current.anchor.slice(0, 4)) + step;
      update({ anchor: `${String(year).padStart(4, '0')}-01-01`, day: null });
    } else {
      update({ anchor: addDays(weekStartOf(current.anchor), step * 7), day: null });
    }
  }

  // A wide screen adds to the day chosen by its heading; a phone to the day it shows.
  function addVisit() {
    const current = currentState();
    let day = current.day;
    if (!day && isCompact && current.view === 'week') {
      const days = weekDays(weekStartOf(current.anchor));
      day = days[0];
      if (days.includes(today)) {
        day = today;
      }
    }
    if (day && day < today) {
      openForm({ tila: 'toteutunut', pvm: day });
    } else if (day) {
      openForm({ tila: 'laaja', pvm: day });
    } else {
      openForm({ tila: 'laaja' });
    }
  }

  // A wide screen shows Viikko and Kuukausi in the page header; a phone above the calendar.
  let toggleView: CalendarView | null = state.view;
  if (countCriteria(state.criteria) > 0) {
    toggleView = null;
  }
  const toggle = <ViewToggle view={toggleView} onSelect={selectView} />;
  let headerToggle = null;
  if (!isCompact) {
    headerToggle = toggle;
  }
  const header = (
    <PageHeader title={title} icon={CalendarDays}>
      {headerToggle}
    </PageHeader>
  );

  if (errorKind) {
    return (
      <PageContainer width="wide" header={header}>
        <div className="visit-load-error">
          <StatusBanner variant="error" message={getVisitErrorMessage(errorKind)} />
          <Button variant="secondary" onClick={reload}>
            Yritä uudelleen
          </Button>
        </div>
      </PageContainer>
    );
  }
  if (!options) {
    return (
      <PageContainer width="wide" header={header}>
        <StatusBanner variant="loading" message="Ladataan käyntejä…" />
      </PageContainer>
    );
  }

  // While a new period loads, the filters and the period navigation stay; only the calendar waits.
  let visits: VisitRecord[] = [];
  if (loadedVisits) {
    visits = loadedVisits;
  }
  const loadingBanner = <StatusBanner variant="loading" message="Ladataan käyntejä…" />;
  const years = yearChoices(visits, today, state.anchor, gateway.loadsEveryVisit);
  const criteriaCount = countCriteria(state.criteria);
  const isSearch = criteriaCount > 0;

  const filters = (
    <SearchFilters
      criteria={state.criteria}
      options={options}
      periodText={formatDateRange(periodFrom, periodTo)}
      years={years}
      today={today}
      onChange={changeCriteria}
    />
  );
  let filterArea = filters;
  if (isCompact) {
    let searchLabel = 'Haku';
    if (criteriaCount > 0) {
      searchLabel = `Haku (${criteriaCount})`;
    }
    let panel = null;
    if (isSearchOpen) {
      panel = (
        <div id="calendar-search-panel" className="calendar-search-panel">
          {filters}
        </div>
      );
    }
    filterArea = (
      <div className="calendar-mobile-tools">
        <div className="calendar-mobile-tools__row">
          {toggle}
          <Button
            variant="secondary"
            icon={Search}
            className="calendar-mobile-tools__search"
            aria-expanded={isSearchOpen}
            aria-controls="calendar-search-panel"
            onClick={() => setIsSearchOpen(!isSearchOpen)}
          >
            {searchLabel}
          </Button>
        </div>
        {panel}
      </div>
    );
  }

  // A source that loads by period searches only the days it loaded; the view says which.
  let searchNote = null;
  if (loadRange.isLimited && !gateway.loadsEveryVisit) {
    searchNote = <StatusBanner message={`Haku kattaa päivät ${formatDateRange(loadRange.from, loadRange.to)}.`} />;
  }

  let main;
  if (isSearch && !loadedVisits) {
    main = (
      <>
        {searchNote}
        {loadingBanner}
      </>
    );
  } else if (isSearch) {
    main = (
      <>
        {searchNote}
        <SearchResults
          visits={searchVisits(visits, state.criteria, today)}
          options={options}
          actions={actions}
          groupBy={state.groupBy}
          openGroups={state.openGroups}
          onGroupByChange={(groupBy: GroupBy) => update({ groupBy, openGroups: [] })}
          onToggleGroup={(id: number) => {
            const opened = currentState().openGroups;
            let openGroups = [...opened, id];
            if (opened.includes(id)) {
              openGroups = [];
              for (const openId of opened) {
                if (openId !== id) {
                  openGroups.push(openId);
                }
              }
            }
            update({ openGroups });
          }}
          onClear={clearCriteria}
        />
      </>
    );
  } else {
    let calendar = (
      <WeekView
        monday={monday}
        today={today}
        visits={visits}
        options={options}
        actions={actions}
        selectedDay={state.day}
        isCompact={isCompact}
        onSelectDay={(day) => update({ day })}
      />
    );
    if (!loadedVisits) {
      calendar = loadingBanner;
    } else if (state.view === 'month') {
      calendar = (
        <MonthView
          month={month}
          today={today}
          visits={visits}
          options={options}
          actions={actions}
          isCompact={isCompact}
          onOpenDay={(day) => update({ day })}
        />
      );
    } else if (state.view === 'year') {
      calendar = (
        <YearView
          year={Number(state.anchor.slice(0, 4))}
          today={today}
          visits={visits}
          onOpenMonth={(shownMonth) => update({ view: 'month', anchor: firstOfMonth(shownMonth), day: null })}
        />
      );
    }
    let summary = null;
    if (loadedVisits) {
      summary = <PeriodSummary title={summaryTitle} totals={calculateTotals(visitsInPeriod(visits, periodFrom, periodTo))} />;
    }
    main = (
      <>
        <PeriodNavigation
          view={state.view}
          title={periodTitle}
          anchor={state.anchor}
          isCurrent={isCurrentPeriod}
          years={years}
          onPrevious={() => movePeriod(-1)}
          onNext={() => movePeriod(1)}
          onCurrent={() => update({ anchor: today, day: null })}
          onPick={(day) => update({ anchor: day, day: null })}
          onAdd={addVisit}
        />
        {calendar}
        {summary}
      </>
    );
  }

  let dialog = null;
  let openVisit: VisitRecord | null = null;
  if (state.visitId !== null) {
    for (const visit of visits) {
      if (visit.id === state.visitId) {
        openVisit = visit;
      }
    }
  }
  if (pending) {
    dialog = (
      <ConfirmDialog
        pending={pending}
        options={options}
        error={pendingError}
        isChanging={isChanging}
        onConfirm={confirmPending}
        onClose={() => setPending(null)}
      />
    );
  } else if (openVisit) {
    dialog = (
      <CalendarDialog title="Käynnin tiedot" subtitle={visitName(openVisit, options)} onClose={() => update({ visitId: null })}>
        <VisitDetail visit={openVisit} options={options} actions={actions} today={today} />
      </CalendarDialog>
    );
  } else if (state.view === 'month' && state.day && !isSearch && loadedVisits) {
    const day = state.day;
    const dayVisits = visitsOnDay(visits, day);
    let list = <p className="calendar-day__empty">Ei sovittuja käyntejä.</p>;
    if (dayVisits.length > 0) {
      list = (
        <div className="calendar-day__list">
          {dayVisits.map((visit) => (
            <VisitCard key={visit.id} visit={visit} options={options} actions={actions} />
          ))}
        </div>
      );
    }
    dialog = (
      <CalendarDialog
        title={`${formatWeekdayDate(day)}${day.slice(0, 4)}`}
        subtitle={countText(dayVisits.length)}
        onClose={() => update({ day: null })}
      >
        {list}
        <div className="calendar-detail__actions">
          <Button variant="brand" onClick={addVisit}>
            Lisää käynti tälle päivälle
          </Button>
        </div>
      </CalendarDialog>
    );
  }

  return (
    <PageContainer width="wide" header={header}>
      <div className="calendar-page">
        {filterArea}
        {main}
      </div>
      {dialog}
    </PageContainer>
  );
}

interface ConfirmDialogProps {
  pending: PendingChange;
  options: CalendarOptions;
  error: string;
  isChanging: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

/** Asks before a visit is cancelled or deleted. Deleting is a development preview action only. */
function ConfirmDialog({ pending, options, error, isChanging, onConfirm, onClose }: ConfirmDialogProps) {
  let title = 'Perutaanko käynti?';
  let text = 'Käynti merkitään perutuksi. Se säilyy käyntihistoriassa.';
  let confirmLabel = 'Peru käynti';
  if (pending.kind === 'delete') {
    title = 'Poistetaanko käynti?';
    text =
      'Poisto on kehitysesikatselun toiminto: käynti poistetaan esikatselun tiedoista. Oikeassa palvelussa käyntiä ei voi poistaa.';
    confirmLabel = 'Poista käynti';
  }
  let errorBanner = null;
  if (error) {
    errorBanner = <StatusBanner variant="error" message={error} />;
  }
  return (
    <CalendarDialog title={title} subtitle={visitName(pending.visit, options)} onClose={onClose} role="alertdialog">
      <p className="calendar-dialog__text">{text}</p>
      {errorBanner}
      <div className="calendar-detail__actions">
        <Button variant="secondary" onClick={onClose}>
          Takaisin
        </Button>
        <Button variant="brand" onClick={onConfirm} disabled={isChanging}>
          {confirmLabel}
        </Button>
      </div>
    </CalendarDialog>
  );
}
