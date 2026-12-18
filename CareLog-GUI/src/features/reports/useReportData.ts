import { useCallback, useEffect, useState } from 'react';
import type { ReportFigures, ReportGateway, ReportOptions } from './reportGateway';
import type { ReportPeriod } from './reportPeriods';

/** The periods one view needs, all with the same limits. */
export interface ReportRequest {
  current: ReportPeriod;
  previous: ReportPeriod;
  /** The months of a year view, or none. */
  months: ReportPeriod[];
  clientId: number | null;
  serviceId: number | null;
}

export interface ReportData {
  current: ReportFigures;
  previous: ReportFigures;
  months: ReportFigures[];
}

interface Loaded<T> {
  key: string;
  value: T;
}

/** The clients and services of the filters; reload() tries again after a failure. */
export function useReportOptions(gateway: ReportGateway) {
  const [options, setOptions] = useState<ReportOptions | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;
    async function load() {
      setFailed(false);
      try {
        const loaded = await gateway.loadOptions();
        if (isCurrent) {
          setOptions(loaded);
        }
      } catch {
        if (isCurrent) {
          setFailed(true);
        }
      }
    }
    load();
    return () => {
      isCurrent = false;
    };
  }, [gateway, attempt]);

  const reload = useCallback(() => setAttempt((current) => current + 1), []);
  return { options, failed, reload };
}

/**
 * The figures of a request. The result is kept with the request it answers, so the figures of
 * a previous choice are never shown under a new title, and an answer that comes late is dropped.
 */
export function useReportFigures(gateway: ReportGateway, request: ReportRequest | null) {
  const key = JSON.stringify(request);
  const [loaded, setLoaded] = useState<Loaded<ReportData> | null>(null);
  const [failedKey, setFailedKey] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    // The key stands for the request, so a new object with the same content loads nothing.
    const parsed = JSON.parse(key) as ReportRequest | null;
    if (parsed === null) {
      return undefined;
    }
    const asked = parsed;
    let isCurrent = true;
    async function load() {
      const limits = { clientId: asked.clientId, serviceId: asked.serviceId };
      try {
        const current = gateway.loadFigures({ ...asked.current, ...limits });
        const previous = gateway.loadFigures({ ...asked.previous, ...limits });
        const months: Promise<ReportFigures>[] = [];
        for (const month of asked.months) {
          months.push(gateway.loadFigures({ ...month, ...limits }));
        }
        const [currentFigures, previousFigures, monthFigures] = await Promise.all([
          current,
          previous,
          Promise.all(months),
        ]);
        if (isCurrent) {
          setLoaded({ key, value: { current: currentFigures, previous: previousFigures, months: monthFigures } });
        }
      } catch {
        if (isCurrent) {
          setFailedKey(key);
        }
      }
    }
    setFailedKey('');
    load();
    return () => {
      isCurrent = false;
    };
  }, [gateway, key, attempt]);

  const reload = useCallback(() => setAttempt((current) => current + 1), []);
  let data: ReportData | null = null;
  if (loaded && loaded.key === key) {
    data = loaded.value;
  }
  return { data, failed: request !== null && failedKey === key, reload };
}
