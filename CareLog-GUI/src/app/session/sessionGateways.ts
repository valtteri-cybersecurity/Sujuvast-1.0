// The HTTP gateways of one organization. They are made only from the organization the server
// listed for the session, and dropped with it when the session ends.
import { createContext, useContext } from 'react';
import { createHttpAliasClientGateway } from '../../api/aliasClientApi';
import { createHttpCalendarGateway } from '../../api/calendarApi';
import { createHttpAliasHomeGateway } from '../../api/homeApi';
import { createHttpReportGateway } from '../../api/reportApi';
import { createHttpRouteGateway } from '../../api/routeApi';
import { createHttpServiceGateway } from '../../api/serviceApi';
import { createHttpVisitGateway } from '../../api/visitApi';

export interface SessionGateways {
  organizationId: number;
  home: ReturnType<typeof createHttpAliasHomeGateway>;
  visit: ReturnType<typeof createHttpVisitGateway>;
  calendar: ReturnType<typeof createHttpCalendarGateway>;
  aliasClients: ReturnType<typeof createHttpAliasClientGateway>;
  services: ReturnType<typeof createHttpServiceGateway>;
  routes: ReturnType<typeof createHttpRouteGateway>;
  reports: ReturnType<typeof createHttpReportGateway>;
}

export function createSessionGateways(organizationId: number): SessionGateways {
  return {
    organizationId,
    home: createHttpAliasHomeGateway(organizationId),
    visit: createHttpVisitGateway(organizationId),
    calendar: createHttpCalendarGateway(organizationId),
    aliasClients: createHttpAliasClientGateway(organizationId),
    services: createHttpServiceGateway(organizationId),
    routes: createHttpRouteGateway(organizationId),
    reports: createHttpReportGateway(organizationId),
  };
}

export const GatewaysContext = createContext<SessionGateways | null>(null);

/** The gateways of the selected organization. Only pages inside RequireSession may use them. */
export function useSessionGateways(): SessionGateways {
  const gateways = useContext(GatewaysContext);
  if (!gateways) {
    throw new Error('No session organization');
  }
  return gateways;
}
