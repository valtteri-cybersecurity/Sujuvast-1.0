import { useSyncExternalStore } from 'react';

// The same limit as the CSS: below it the hamburger header replaces the desktop sidebar.
export const COMPACT_LAYOUT_QUERY = '(max-width: 1023px)';

function subscribe(onChange: () => void) {
  if (!window.matchMedia) {
    return () => {};
  }
  const query = window.matchMedia(COMPACT_LAYOUT_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

function isCompact(): boolean {
  if (!window.matchMedia) {
    return false;
  }
  return window.matchMedia(COMPACT_LAYOUT_QUERY).matches;
}

export function useCompactLayout(): boolean {
  return useSyncExternalStore(subscribe, isCompact);
}
