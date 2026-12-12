import { useSyncExternalStore } from 'react';

// From this width a register shows its records as a table.
export const WIDE_LAYOUT_QUERY = '(min-width: 1200px)';

function subscribe(onChange: () => void) {
  if (!window.matchMedia) {
    return () => {};
  }
  const query = window.matchMedia(WIDE_LAYOUT_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

function isWide(): boolean {
  if (!window.matchMedia) {
    return false;
  }
  return window.matchMedia(WIDE_LAYOUT_QUERY).matches;
}

export function useWideLayout(): boolean {
  return useSyncExternalStore(subscribe, isWide);
}
