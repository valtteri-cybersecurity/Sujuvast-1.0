import { useCallback, useEffect, useState } from 'react';
import type { CalendarOptions, VisitRange, VisitRecord } from '../../types/visitRecord';
import { errorKindOf } from '../visits/visitGateway';
import type { VisitErrorKind } from '../visits/visitGateway';
import type { VisitCalendarGateway } from './calendarGateway';

interface CalendarData {
  /** The visits of the asked range, or null while they are loading. */
  visits: VisitRecord[] | null;
  options: CalendarOptions | null;
  errorKind: VisitErrorKind | null;
  reload: () => void;
}

interface LoadedVisits {
  /** The range the visits were loaded for; an empty key when the source loads every visit. */
  key: string;
  visits: VisitRecord[];
}

interface VisitsError {
  key: string;
  kind: VisitErrorKind;
}

/** A failed read never saved anything, so its outcome is never unknown. */
function readErrorKind(error: unknown): VisitErrorKind {
  const kind = errorKindOf(error);
  if (kind === 'unknown-outcome') {
    return 'unavailable';
  }
  return kind;
}

/**
 * Loads the client and service names once and the visits of the asked range; reload() loads
 * them again after a change. A source that loads every visit is loaded once whatever the range.
 * A response that comes after the range has changed is dropped, so an older period never
 * replaces a newer one.
 */
export function useCalendarData(gateway: VisitCalendarGateway, range: VisitRange): CalendarData {
  const [options, setOptions] = useState<CalendarOptions | null>(null);
  const [loaded, setLoaded] = useState<LoadedVisits | null>(null);
  const [optionsError, setOptionsError] = useState<VisitErrorKind | null>(null);
  const [visitsError, setVisitsError] = useState<VisitsError | null>(null);
  const [attempt, setAttempt] = useState(0);

  let from = range.from;
  let to = range.to;
  if (gateway.loadsEveryVisit) {
    from = '';
    to = '';
  }
  const key = `${from}/${to}`;

  useEffect(() => {
    let isCurrent = true;
    setOptionsError(null);
    gateway
      .loadOptions()
      .then((loadedOptions) => {
        if (isCurrent) {
          setOptions(loadedOptions);
        }
      })
      .catch((error: unknown) => {
        if (isCurrent) {
          setOptionsError(readErrorKind(error));
        }
      });
    return () => {
      isCurrent = false;
    };
  }, [gateway, attempt]);

  useEffect(() => {
    let isCurrent = true;
    // A period left before it has loaded stops asking the server for its remaining pages.
    const controller = new AbortController();
    const loadKey = `${from}/${to}`;
    setVisitsError(null);
    gateway
      .loadVisits({ from, to }, controller.signal)
      .then((visits) => {
        if (isCurrent) {
          setLoaded({ key: loadKey, visits });
        }
      })
      .catch((error: unknown) => {
        if (isCurrent) {
          setVisitsError({ key: loadKey, kind: readErrorKind(error) });
        }
      });
    return () => {
      isCurrent = false;
      controller.abort();
    };
  }, [gateway, from, to, attempt]);

  const reload = useCallback(() => {
    setAttempt((current) => current + 1);
  }, []);

  // The visits of another range are never shown for this one.
  let visits: VisitRecord[] | null = null;
  if (loaded && loaded.key === key) {
    visits = loaded.visits;
  }
  // The error of another range is never shown for this one either.
  let errorKind = optionsError;
  if (errorKind === null && visitsError && visitsError.key === key) {
    errorKind = visitsError.kind;
  }
  return { visits, options, errorKind, reload };
}
