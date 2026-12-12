import { useCallback, useEffect, useState } from 'react';

/**
 * Loads the data of a register and loads it again on request. The loader must keep its
 * identity between renders (useCallback), or it is loaded on every render.
 */
export function useLoadedData<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [failed, setFailed] = useState(false);

  /** Resolves to false when the data could not be loaded. */
  const refresh = useCallback(async (): Promise<boolean> => {
    try {
      const loaded = await load();
      setData(loaded);
      setFailed(false);
      return true;
    } catch {
      setFailed(true);
      return false;
    }
  }, [load]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return { data, failed, refresh };
}
