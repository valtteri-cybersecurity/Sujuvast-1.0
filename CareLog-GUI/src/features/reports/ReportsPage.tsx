import { useEffect, useRef, useState } from 'react';
import { BarChart3, Calendar, CalendarDays, CalendarRange, CalendarSearch } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { Button } from '../../components/Button';
import { PageContainer } from '../../components/PageContainer';
import { PageHeader } from '../../components/PageHeader';
import { StatusBanner } from '../../components/StatusBanner';
import { useCompactLayout } from '../../hooks/useCompactLayout';
import { findName } from '../calendar/calendarRules';
import { NameCombobox } from '../calendar/NameCombobox';
import { PeriodNavigation } from '../calendar/PeriodNavigation';
import { dateInVisitZone } from '../visits/visitTime';
import { ComparisonBars, MonthBars } from './ReportBars';
import { ReportExport } from './ReportExport';
import { isEmptyReport, missingDataNotes } from './reportFormat';
import type { ReportMeasure } from './reportFormat';
import type { ReportGateway, ReportQuery } from './reportGateway';
import {
  containsToday,
  isReportDate,
  monthsOfYear,
  moveAnchor,
  periodOf,
  periodTitle,
  previousLabel,
  previousPeriod,
  rangeError,
  readReportState,
  shortPeriodTitle,
  writeReportState,
} from './reportPeriods';
import type { ReportPeriodKind, ReportState } from './reportPeriods';
import { ReportSummary } from './ReportSummary';
import { useReportFigures, useReportOptions } from './useReportData';
import type { ReportRequest } from './useReportData';

const KINDS: { kind: ReportPeriodKind; label: string; icon: typeof CalendarDays }[] = [
  { kind: 'week', label: 'Viikko', icon: CalendarDays },
  { kind: 'month', label: 'Kuukausi', icon: CalendarRange },
  { kind: 'year', label: 'Vuosi', icon: Calendar },
  { kind: 'range', label: 'Aikaväli', icon: CalendarSearch },
];

interface KindToggleProps {
  kind: ReportPeriodKind;
  onSelect: (kind: ReportPeriodKind) => void;
}

function KindToggle({ kind, onSelect }: KindToggleProps) {
  return (
    <div className="calendar-toggle reports-kinds" role="group" aria-label="Raportin jakso">
      {KINDS.map((item) => {
        const Icon = item.icon;
        return (
          <button
            key={item.kind}
            type="button"
            className="calendar-toggle__button"
            aria-pressed={item.kind === kind}
            onClick={() => onSelect(item.kind)}
          >
            <Icon aria-hidden="true" />
            <span>{item.label}</span>
          </button>
        );
      })}
    </div>
  );
}

/** The text being typed in a date field, otherwise the saved date. */
function shownDate(typed: string | null, saved: string): string {
  if (typed !== null) {
    return typed;
  }
  return saved;
}

/** The years of the year menu: ten back from today and the next one, the shown year included. */
function yearChoices(today: string, anchor: string): number[] {
  const current = Number(today.slice(0, 4));
  const shown = Number(anchor.slice(0, 4));
  const highest = Math.max(current + 1, shown);
  const lowest = Math.min(current - 10, shown);
  const years: number[] = [];
  for (let year = highest; year >= lowest; year -= 1) {
    years.push(year);
  }
  return years;
}

interface ReportsPageProps {
  gateway: ReportGateway;
}

/**
 * Raportit: the figures of a week, a month, a year or a free range, limited to a client or a
 * service, beside the period before. Every figure comes from the gateway; the state lives in
 * the address, so nothing is kept in the browser storage.
 */
export function ReportsPage({ gateway }: ReportsPageProps) {
  const isCompact = useCompactLayout();
  const [params, setParams] = useSearchParams();
  const [measure, setMeasure] = useState<ReportMeasure>('visits');
  const today = dateInVisitZone(new Date());
  const state = readReportState(params, today);
  const { options, failed: optionsFailed, reload: reloadOptions } = useReportOptions(gateway);

  // A second change can come before the first one is rendered; each starts from the latest.
  const latestParams = useRef(params);
  useEffect(() => {
    latestParams.current = params;
  }, [params]);

  function update(changes: Partial<ReportState>, replace = false) {
    const next: ReportState = { ...readReportState(latestParams.current, today), ...changes };
    const written = writeReportState(next, today);
    latestParams.current = written;
    setParams(written, { replace });
  }

  // A date field gives a half-typed date as empty or with a year such as 0002. The address
  // changes later than the field, and writing an older value back would clear what is being
  // typed, so the field shows its own text until it loses the focus. A whole day that a report
  // can show goes to the address at once, in place of the earlier range so that typing makes no
  // history entries. A field left empty empties its end of the range; anything else unfinished
  // gives way to the saved day.
  const [typedFrom, setTypedFrom] = useState<string | null>(null);
  const [typedTo, setTypedTo] = useState<string | null>(null);

  function typeRangeFrom(value: string) {
    setTypedFrom(value);
    if (isReportDate(value)) {
      update({ rangeFrom: value }, true);
    }
  }

  function leaveRangeFrom() {
    if (typedFrom === '') {
      update({ rangeFrom: '' }, true);
    }
    setTypedFrom(null);
  }

  function typeRangeTo(value: string) {
    setTypedTo(value);
    if (isReportDate(value)) {
      update({ rangeTo: value }, true);
    }
  }

  function leaveRangeTo() {
    if (typedTo === '') {
      update({ rangeTo: '' }, true);
    }
    setTypedTo(null);
  }

  function clearFilters() {
    update({ clientId: null, serviceId: null });
    // The button goes away with the filters, so the focus moves to the first filter, not the page.
    const field = document.getElementById('reports-client');
    if (field) {
      field.focus();
    }
  }

  const period = periodOf(state);

  function selectKind(kind: ReportPeriodKind) {
    if (kind === 'range' && period && (!state.rangeFrom || !state.rangeTo)) {
      // A new range starts from the period on the screen, so it can be reported at once.
      update({ kind, rangeFrom: period.from, rangeTo: period.to });
      return;
    }
    update({ kind });
  }

  // An id of the address that names no client or service is dropped, never applied unseen.
  let clientId: number | null = null;
  let serviceId: number | null = null;
  if (options) {
    if (state.clientId !== null && findName(options.clients, state.clientId)) {
      clientId = state.clientId;
    }
    if (state.serviceId !== null && findName(options.services, state.serviceId)) {
      serviceId = state.serviceId;
    }
  }

  const isCombined = clientId !== null && serviceId !== null && !gateway.combinedFilter;
  let request: ReportRequest | null = null;
  if (period && options && !isCombined) {
    let months: ReportRequest['months'] = [];
    if (state.kind === 'year') {
      months = monthsOfYear(period.from.slice(0, 4));
    }
    request = {
      current: period,
      previous: previousPeriod(state.kind, period),
      months,
      clientId,
      serviceId,
    };
  }
  const { data, failed, reload } = useReportFigures(gateway, request);

  const toggle = <KindToggle kind={state.kind} onSelect={selectKind} />;
  let headerToggle = null;
  if (!isCompact) {
    headerToggle = toggle;
  }
  const header = (
    <PageHeader title="Raportit" icon={BarChart3}>
      {headerToggle}
    </PageHeader>
  );

  let rangeFields = null;
  if (state.kind === 'range') {
    rangeFields = (
      <div className="calendar-filters__details reports-range" role="group" aria-label="Aikaväli">
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="reports-from">
            Alkaen
          </label>
          <input
            id="reports-from"
            className="visit-control"
            type="date"
            value={shownDate(typedFrom, state.rangeFrom)}
            onChange={(event) => typeRangeFrom(event.target.value)}
            onBlur={leaveRangeFrom}
          />
        </div>
        <div className="calendar-field">
          <label className="calendar-field__label" htmlFor="reports-to">
            Päättyen
          </label>
          <input
            id="reports-to"
            className="visit-control"
            type="date"
            value={shownDate(typedTo, state.rangeTo)}
            onChange={(event) => typeRangeTo(event.target.value)}
            onBlur={leaveRangeTo}
          />
        </div>
      </div>
    );
  }

  let clearButton = null;
  if (clientId !== null || serviceId !== null) {
    clearButton = (
      <button type="button" className="calendar-text-button" onClick={clearFilters}>
        Poista rajaukset
      </button>
    );
  }
  let filters = null;
  if (options) {
    filters = (
      <div className="reports-filters">
        {rangeFields}
        <NameCombobox
          id="reports-client"
          label="Asiakas"
          placeholder="Hae asiakasta…"
          allLabel="Kaikki asiakkaat"
          names={options.clients}
          selectedId={clientId}
          onSelect={(chosen) => update({ clientId: chosen })}
        />
        <NameCombobox
          id="reports-service"
          label="Palvelu"
          placeholder="Hae palvelua…"
          allLabel="Kaikki palvelut"
          names={options.services}
          selectedId={serviceId}
          onSelect={(chosen) => update({ serviceId: chosen })}
        />
        {clearButton}
      </div>
    );
  }

  let navigation = null;
  if (state.kind !== 'range' && period) {
    navigation = (
      <PeriodNavigation
        view={state.kind}
        title={periodTitle(state.kind, period)}
        anchor={state.anchor}
        isCurrent={containsToday(state.kind, state.anchor, today)}
        years={yearChoices(today, state.anchor)}
        onPrevious={() => update({ anchor: moveAnchor(state.kind, state.anchor, -1) })}
        onNext={() => update({ anchor: moveAnchor(state.kind, state.anchor, 1) })}
        onCurrent={() => update({ anchor: today })}
        onPick={(day) => update({ anchor: day })}
      />
    );
  } else if (state.kind === 'range') {
    // Mounted with the range fields even without a valid range, so each new range is announced.
    let rangeTitle = '';
    if (period) {
      rangeTitle = periodTitle(state.kind, period);
    }
    navigation = (
      <p className="reports-period" aria-live="polite">
        {rangeTitle}
      </p>
    );
  }

  let content = null;
  let exportQuery: ReportQuery | null = null;
  if (optionsFailed || failed) {
    let retry = reload;
    if (optionsFailed) {
      retry = reloadOptions;
    }
    content = (
      <div className="visit-load-error">
        <StatusBanner variant="error" message="Raportin lataaminen epäonnistui. Yritä myöhemmin uudelleen." />
        <Button variant="secondary" onClick={retry}>
          Yritä uudelleen
        </Button>
      </div>
    );
  } else if (!period) {
    content = <StatusBanner variant="error" message={rangeError(state.rangeFrom, state.rangeTo)} />;
  } else if (isCombined) {
    content = (
      <StatusBanner
        variant="info"
        message="Raporttia ei voi vielä rajata yhtä aikaa asiakkaan ja palvelun mukaan. Poista toinen rajaus."
      />
    );
  } else if (!data || !options || !request) {
    content = <StatusBanner variant="loading" message="Ladataan raporttia…" />;
  } else {
    exportQuery = { ...request.current, clientId: request.clientId, serviceId: request.serviceId };
    const notes = missingDataNotes(data.current);
    let preview = null;
    if (gateway.isPreview) {
      preview = <StatusBanner variant="info" message="Esikatselu: luvut ovat synteettistä esimerkkidataa." />;
    }
    let empty = null;
    if (isEmptyReport(data.current)) {
      empty = <StatusBanner variant="info" message="Valitulla jaksolla ei ole käyntejä." />;
    }
    let noteList = null;
    if (notes.length > 0) {
      noteList = (
        <ul className="reports-notes" aria-label="Puuttuvat tiedot">
          {notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      );
    }
    let chart = (
      <ComparisonBars
        current={data.current}
        previous={data.previous}
        currentLabel={shortPeriodTitle(state.kind, request.current, false)}
        previousLabel={shortPeriodTitle(state.kind, request.previous, true)}
      />
    );
    if (state.kind === 'year') {
      chart = (
        <MonthBars
          year={period.from.slice(0, 4)}
          months={data.months}
          measure={measure}
          onSelectMeasure={setMeasure}
        />
      );
    }
    content = (
      <>
        {preview}
        {empty}
        <ReportSummary figures={data.current} previous={data.previous} previousLabel={previousLabel(state.kind)} />
        {noteList}
        {chart}
      </>
    );
  }

  let compactToggle = null;
  if (isCompact) {
    compactToggle = toggle;
  }

  return (
    <PageContainer width="wide" header={header}>
      <div className="reports-page">
        {compactToggle}
        {filters}
        {navigation}
        {content}
        <ReportExport exportReport={gateway.exportReport} query={exportQuery} />
      </div>
    </PageContainer>
  );
}
