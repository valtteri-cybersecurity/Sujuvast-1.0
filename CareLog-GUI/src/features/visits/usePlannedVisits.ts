import { useEffect, useState } from 'react';
import type { PlannedVisitSummary } from '../../types/visit';
import { VisitGatewayError } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';

/** Loads the planned visits each time the completion view is opened, so the list is current. */
export function usePlannedVisits(gateway: VisitGateway) {
  const [visits, setVisits] = useState<PlannedVisitSummary[] | null>(null);
  const [errorKind, setErrorKind] = useState<VisitErrorKind | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;

    async function load() {
      setErrorKind(null);
      setVisits(null);
      try {
        const loaded = await gateway.loadPlannedVisits();
        if (isCurrent) {
          setVisits(loaded);
        }
      } catch (error) {
        if (!isCurrent) {
          return;
        }
        if (error instanceof VisitGatewayError) {
          setErrorKind(error.kind);
        } else {
          setErrorKind('unavailable');
        }
      }
    }

    load();
    return () => {
      isCurrent = false;
    };
  }, [gateway, attempt]);

  function reload() {
    setAttempt(attempt + 1);
  }

  return { visits, errorKind, reload };
}
