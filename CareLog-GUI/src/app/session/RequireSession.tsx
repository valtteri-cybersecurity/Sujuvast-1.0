// The guard of every page after sign-in. A page is shown only for a session the server
// confirmed, within an organization the server listed for it.
import { useEffect, useMemo } from 'react';
import type { ReactNode } from 'react';
import { Navigate } from 'react-router-dom';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { GatewaysContext, createSessionGateways } from './sessionGateways';
import { useSession } from './sessionState';

function SessionNotice({ children }: { children: ReactNode }) {
  return (
    <div className="login-page">
      <Card className="login-card" padded>
        {children}
      </Card>
    </div>
  );
}

function SessionGatewaysProvider({ organizationId, children }: { organizationId: number; children: ReactNode }) {
  const gateways = useMemo(() => createSessionGateways(organizationId), [organizationId]);
  return <GatewaysContext.Provider value={gateways}>{children}</GatewaysContext.Provider>;
}

export function RequireSession({ children }: { children: ReactNode }) {
  const session = useSession();
  const status = session?.state.status;
  const refresh = session?.refresh;

  useEffect(() => {
    if (status === 'checking' && refresh) {
      void refresh();
    }
  }, [status, refresh]);

  if (!session || session.state.status === 'signed-out') {
    return <Navigate to="/kirjaudu" replace />;
  }
  const state = session.state;
  if (state.status === 'checking') {
    return (
      <SessionNotice>
        <p role="status">Ladataan…</p>
      </SessionNotice>
    );
  }
  if (state.status === 'unavailable') {
    return (
      <SessionNotice>
        <p role="alert">Palvelu ei ole juuri nyt käytettävissä. Yritä myöhemmin uudelleen.</p>
        <Button onClick={() => void session.refresh()}>Yritä uudelleen</Button>
      </SessionNotice>
    );
  }
  if (state.status === 'no-organization') {
    return (
      <SessionNotice>
        <p role="alert">Tunnuksellasi ei ole käytössä olevaa organisaatiota.</p>
      </SessionNotice>
    );
  }
  if (state.status === 'choose-organization') {
    const buttons = [];
    for (const organization of state.organizations) {
      buttons.push(
        <li key={organization.id}>
          <Button fullWidth onClick={() => session.selectOrganization(organization.id)}>
            {organization.name}
          </Button>
        </li>,
      );
    }
    return (
      <SessionNotice>
        <h1 id="organization-title">Valitse organisaatio</h1>
        <ul className="organization-list" aria-labelledby="organization-title">
          {buttons}
        </ul>
      </SessionNotice>
    );
  }

  return (
    <SessionGatewaysProvider key={state.organization.id} organizationId={state.organization.id}>
      {children}
    </SessionGatewaysProvider>
  );
}
