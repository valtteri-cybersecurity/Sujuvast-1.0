import { useSyncExternalStore } from 'react';

// From this width the detail panel beside the list has room for the whole table of client routes,
// actions included; a narrower screen or a zoomed page shows the routes as cards.
export const ROUTE_TABLE_QUERY = '(min-width: 1400px)';

function subscribe(onChange: () => void) {
  if (!window.matchMedia) {
    return () => {};
  }
  const query = window.matchMedia(ROUTE_TABLE_QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

function hasRoomForTable(): boolean {
  if (!window.matchMedia) {
    return false;
  }
  return window.matchMedia(ROUTE_TABLE_QUERY).matches;
}

export function useRouteTableLayout(): boolean {
  return useSyncExternalStore(subscribe, hasRoomForTable);
}
