// The pages after sign-in with the HTTP gateways of the session organization. No preview
// gateway or demo data is imported here.
import { VisitsPage } from '../../features/calendar/VisitsPage';
import { AliasClientsPage } from '../../features/clients/alias/AliasClientsPage';
import { HomePage } from '../../features/home/HomePage';
import { ReportsPage } from '../../features/reports/ReportsPage';
import { RoutesPage } from '../../features/routes/RoutesPage';
import { ServicesPage } from '../../features/services/ServicesPage';
import { VisitPage } from '../../features/visits/VisitPage';
import { AppLayout } from '../../layouts/AppLayout';
import { RequireSession } from './RequireSession';
import { useSessionGateways } from './sessionGateways';
import { useSession } from './sessionState';

export function SessionLayout() {
  const session = useSession();
  async function signOut(): Promise<boolean> {
    if (!session) {
      return false;
    }
    return session.signOut();
  }
  return (
    <RequireSession>
      <AppLayout onSignOut={signOut} />
    </RequireSession>
  );
}

export function HomeRoute() {
  return <HomePage gateway={useSessionGateways().home} />;
}

export function VisitRoute() {
  const gateways = useSessionGateways();
  return <VisitPage gateway={gateways.visit} calendarGateway={gateways.calendar} />;
}

export function CalendarRoute() {
  return <VisitsPage gateway={useSessionGateways().calendar} />;
}

export function ClientsRoute() {
  // Sujuvast 1.0 uses only the alias profile.
  return <AliasClientsPage gateway={useSessionGateways().aliasClients} />;
}

export function ServicesRoute() {
  return <ServicesPage gateway={useSessionGateways().services} />;
}

export function RoutesRoute() {
  return <RoutesPage gateway={useSessionGateways().routes} />;
}

export function ReportsRoute() {
  return <ReportsPage gateway={useSessionGateways().reports} />;
}
