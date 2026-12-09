import { useCallback, useEffect, useState } from 'react';
import type { ErrandPlace } from '../../types/visit';
import type { DistanceLookup } from './routeRules';
import type { ErrandSearchProvider, VisitGateway } from './visitGateway';

export interface PlaceMenu {
  /** The errand places by the user's own names. */
  errandPlaces: string[];
  /** Null when no errand search is available; a place is then only named. */
  search: ErrandSearchProvider | null;
  /** True when the known distances are examples, not a map service's. */
  hasExampleDistances: boolean;
  distance: DistanceLookup;
  /** Keeps a place under the given name. Without a place book it lasts while the page is open. */
  add: (found: ErrandPlace | null, name: string) => Promise<void>;
}

function noDistance(): string | null {
  return null;
}

/** The errand places of the route menus, shared by the detailed view and the completion. */
export function usePlaces(gateway: VisitGateway): PlaceMenu {
  const [errandPlaces, setErrandPlaces] = useState<string[]>([]);
  const book = gateway.places;

  useEffect(() => {
    let isCurrent = true;
    async function load() {
      if (!book) {
        return;
      }
      let names: string[] = [];
      try {
        names = await book.loadPlaces();
      } catch {
        // Places that cannot be read are simply not offered.
        names = [];
      }
      if (isCurrent) {
        setErrandPlaces(names);
      }
    }
    load();
    return () => {
      isCurrent = false;
    };
  }, [book]);

  const add = useCallback(
    async (found: ErrandPlace | null, name: string) => {
      const trimmed = name.trim();
      if (!trimmed) {
        return;
      }
      if (book && found) {
        await book.addPlace(found, trimmed);
      }
      setErrandPlaces((current) => {
        if (current.includes(trimmed)) {
          return current;
        }
        return [...current, trimmed];
      });
    },
    [book],
  );

  let distance: DistanceLookup = noDistance;
  let hasExampleDistances = false;
  if (book) {
    distance = book.distanceKm;
    hasExampleDistances = book.isPreview;
  }

  return { errandPlaces, search: gateway.errandSearch, hasExampleDistances, distance, add };
}
