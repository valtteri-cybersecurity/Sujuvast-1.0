// The signed-in session and its organization. The organization comes only from the server's
// list of the person's memberships and is kept only in memory: a reload asks the server again,
// and neither the address nor the browser storage can choose it.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { authApi as defaultAuthApi } from '../../api/authApi';
import type { AuthApi } from '../../api/authApi';
import { onUnauthorized } from '../../api/client';
import { SessionContext } from './sessionState';
import type { SessionState, SessionValue } from './sessionState';

interface SessionProviderProps {
  children: ReactNode;
  api?: AuthApi;
}

export function SessionProvider({ children, api = defaultAuthApi }: SessionProviderProps) {
  const [state, setState] = useState<SessionState>({ status: 'checking' });
  // Each refresh gets a number, so an older answer never replaces a newer state.
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    generation.current += 1;
    const current = generation.current;
    let next: SessionState;
    try {
      if (!(await api.hasSession())) {
        next = { status: 'signed-out' };
      } else {
        const organizations = await api.listOrganizations();
        if (organizations.length === 0) {
          next = { status: 'no-organization' };
        } else if (organizations.length === 1) {
          next = { status: 'ready', organizations, organization: organizations[0] };
        } else {
          next = { status: 'choose-organization', organizations };
        }
      }
    } catch {
      next = { status: 'unavailable' };
    }
    if (current === generation.current) {
      setState(next);
    }
  }, [api]);

  const clear = useCallback(() => {
    // The organization and every gateway made for it are dropped with this state.
    generation.current += 1;
    setState({ status: 'signed-out' });
  }, []);

  useEffect(() => onUnauthorized(clear), [clear]);

  const selectOrganization = useCallback((organizationId: number) => {
    setState((previous) => {
      if (previous.status !== 'choose-organization' && previous.status !== 'ready') {
        return previous;
      }
      for (const organization of previous.organizations) {
        if (organization.id === organizationId) {
          return { status: 'ready', organizations: previous.organizations, organization };
        }
      }
      return previous;
    });
  }, []);

  const signOut = useCallback(async () => {
    const result = await api.signOut();
    if (result !== 'signed-out') {
      return false;
    }
    clear();
    return true;
  }, [api, clear]);

  const value = useMemo<SessionValue>(
    () => ({ state, refresh, selectOrganization, signOut }),
    [state, refresh, selectOrganization, signOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
