import { useEffect, useState } from 'react';
import type { VisitOptions } from '../../types/visit';
import { VisitGatewayError } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';

export function useVisitOptions(gateway: VisitGateway) {
  const [options, setOptions] = useState<VisitOptions | null>(null);
  const [errorKind, setErrorKind] = useState<VisitErrorKind | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;

    async function load() {
      setErrorKind(null);
      try {
        const loaded = await gateway.loadOptions();
        if (isCurrent) {
          setOptions(loaded);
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

  return { options, errorKind, reload };
}
