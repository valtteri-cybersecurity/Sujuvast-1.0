import { useEffect, useState } from 'react';
import type { PlannedRoute, SavedRoute } from '../../types/visit';
import { defaultRoutesFirst } from './routeRules';
import { VisitGatewayError } from './visitGateway';
import type { VisitErrorKind, VisitGateway } from './visitGateway';

export interface RouteOptions {
  /** Null without a client and while loading. */
  clientRoutes: SavedRoute[] | null;
  clientError: VisitErrorKind | null;
  /** Null while loading or when own routes are not available. */
  ownRoutes: SavedRoute[] | null;
  /** False when the gateway has no own routes yet. */
  ownAvailable: boolean;
  ownError: VisitErrorKind | null;
  /** The route kept with the planned visit; null when none. */
  plannedRoute: PlannedRoute | null;
  /** True once the routes of the client and the planned route are known. */
  isReady: boolean;
  reloadClient: () => void;
}

function kindOf(error: unknown): VisitErrorKind {
  if (error instanceof VisitGatewayError) {
    return error.kind;
  }
  return 'unavailable';
}

/**
 * Loads the routes a route can be chosen from: those of the client, the user's own
 * routes and the route kept with a planned visit. Nothing is stored in the browser.
 */
export function useRouteOptions(gateway: VisitGateway, clientId: number | null, plannedVisitId: number | null): RouteOptions {
  const [clientRoutes, setClientRoutes] = useState<SavedRoute[] | null>(null);
  const [clientError, setClientError] = useState<VisitErrorKind | null>(null);
  const [loadedClient, setLoadedClient] = useState<number | null>(null);
  const [ownRoutes, setOwnRoutes] = useState<SavedRoute[] | null>(null);
  const [ownAvailable, setOwnAvailable] = useState(true);
  const [ownError, setOwnError] = useState<VisitErrorKind | null>(null);
  const [plannedRoute, setPlannedRoute] = useState<PlannedRoute | null>(null);
  const [loadedPlan, setLoadedPlan] = useState<number | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let isCurrent = true;
    async function load() {
      try {
        const loaded = await gateway.loadOwnRoutes();
        if (!isCurrent) {
          return;
        }
        if (loaded === null) {
          setOwnAvailable(false);
        } else {
          setOwnRoutes(loaded);
        }
      } catch (error) {
        if (isCurrent) {
          setOwnError(kindOf(error));
        }
      }
    }
    load();
    return () => {
      isCurrent = false;
    };
  }, [gateway]);

  useEffect(() => {
    let isCurrent = true;
    setClientRoutes(null);
    setClientError(null);
    setLoadedClient(null);
    if (clientId === null) {
      return undefined;
    }
    async function load(id: number) {
      try {
        const loaded = await gateway.loadClientRoutes(id);
        if (isCurrent) {
          setClientRoutes(defaultRoutesFirst(loaded));
          setLoadedClient(id);
        }
      } catch (error) {
        if (isCurrent) {
          setClientError(kindOf(error));
        }
      }
    }
    load(clientId);
    return () => {
      isCurrent = false;
    };
  }, [gateway, clientId, attempt]);

  useEffect(() => {
    let isCurrent = true;
    setPlannedRoute(null);
    setLoadedPlan(null);
    if (plannedVisitId === null) {
      return undefined;
    }
    async function load(id: number) {
      let found: PlannedRoute | null = null;
      try {
        found = await gateway.loadPlannedRoute(id);
      } catch {
        // A route that cannot be read is simply not offered.
        found = null;
      }
      if (isCurrent) {
        setPlannedRoute(found);
        setLoadedPlan(id);
      }
    }
    load(plannedVisitId);
    return () => {
      isCurrent = false;
    };
  }, [gateway, plannedVisitId]);

  function reloadClient() {
    setAttempt(attempt + 1);
  }

  // Own routes that are still loading are not waited for: a planned own route then
  // stays a copy of its legs, which is just as correct.
  let isReady = clientId !== null && loadedClient === clientId && clientRoutes !== null;
  if (plannedVisitId !== null && loadedPlan !== plannedVisitId) {
    isReady = false;
  }

  let shownClientRoutes = clientRoutes;
  if (loadedClient !== clientId) {
    shownClientRoutes = null;
  }
  let shownPlannedRoute = plannedRoute;
  if (loadedPlan !== plannedVisitId) {
    shownPlannedRoute = null;
  }

  return {
    clientRoutes: shownClientRoutes,
    clientError,
    ownRoutes,
    ownAvailable,
    ownError,
    plannedRoute: shownPlannedRoute,
    isReady,
    reloadClient,
  };
}
