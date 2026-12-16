// The session state shared by the provider, the guard and the login form.
import { createContext, useContext } from 'react';
import type { OrganizationMembership } from '../../types/auth';

export type SessionState =
  | { status: 'checking' }
  | { status: 'signed-out' }
  | { status: 'unavailable' }
  | { status: 'no-organization' }
  | { status: 'choose-organization'; organizations: OrganizationMembership[] }
  | { status: 'ready'; organizations: OrganizationMembership[]; organization: OrganizationMembership };

export interface SessionValue {
  state: SessionState;
  /** Reads the session and the organizations from the server again. */
  refresh(): Promise<void>;
  /** Selects one of the organizations the server listed; any other id is ignored. */
  selectOrganization(organizationId: number): void;
  /** Ends the session on the server. True only when the server confirmed it. */
  signOut(): Promise<boolean>;
}

export const SessionContext = createContext<SessionValue | null>(null);

export function useSession(): SessionValue | null {
  return useContext(SessionContext);
}
