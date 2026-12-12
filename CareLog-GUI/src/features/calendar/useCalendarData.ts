import { useCallback, useEffect, useState } from 'react';
import type { CalendarOptions, VisitRecord } from '../../types/visitRecord';
import { errorKindOf } from '../visits/visitGateway';
import type { VisitErrorKind } from '../visits/visitGateway';
import type { VisitCalendarGateway } from './calendarGateway';

interface CalendarData {
  visits: VisitRecord[] | null;
  options: CalendarOptions | null;
  errorKind: VisitErrorKind | null;
  reload: () => void;
}

/** Loads every visit and every client and service name; reload() loads them again after a change. */
export function useCalendarData(gateway: VisitCalendarGateway): CalendarData {
  const [visits, setVisits] = useState<VisitRecord[] | null>(null);
  const [options, setOptions] = useState<CalendarOptions | null>(null);
  const [errorKind, setErrorKind] = useState<VisitErrorKind | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;

    async function load() {
      setErrorKind(null);
      try {
        const loadedOptions = await gateway.loadOptions();
        const loadedVisits = await gateway.loadVisits();
        if (isCurrent) {
          setOptions(loadedOptions);
          setVisits(loadedVisits);
        }
      } catch (error) {
        if (!isCurrent) {
          return;
        }
        let kind = errorKindOf(error);
        if (kind === 'unknown-outcome') {
          kind = 'unavailable';
        }
        setErrorKind(kind);
      }
    }

    load();
    return () => {
      isCurrent = false;
    };
  }, [gateway, attempt]);

  const reload = useCallback(() => {
    setAttempt((current) => current + 1);
  }, []);

  return { visits, options, errorKind, reload };
}
