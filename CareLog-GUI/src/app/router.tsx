import { Navigate, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../features/auth/LoginPage';
import { InvitationPage } from '../features/auth/InvitationPage';
import { VisitsPage } from '../features/calendar/VisitsPage';
import { AliasClientsPage } from '../features/clients/alias/AliasClientsPage';
import { ClientsPage } from '../features/clients/ClientsPage';
import { HomePage } from '../features/home/HomePage';
import { PublicHomePage } from '../features/public/PublicHomePage';
import { PublicIntroPage } from '../features/public/PublicIntroPage';
import { PublicPrivacyPage } from '../features/public/PublicPrivacyPage';
import { PublicLayout } from '../features/public/PublicLayout';
import { ReceiptsPage } from '../features/receipts/ReceiptsPage';
import { ReportsPage } from '../features/reports/ReportsPage';
import { RoutesPage } from '../features/routes/RoutesPage';
import { ServicesPage } from '../features/services/ServicesPage';
import { VisitPage } from '../features/visits/VisitPage';
import { AppLayout } from '../layouts/AppLayout';
import { AuthLayout } from '../layouts/AuthLayout';
import {
  previewClientGateway,
  previewRouteGateway,
  previewServiceGateway,
  previewVisitCalendarGateway,
  previewVisitGateway,
  previewAliasClientGateway,
  previewHomeGateway,
  previewReportGateway,
  previewReceiptGateway,
} from './previewGateways';
import { isBusinessPreviewEnabled } from './clientProfile';
import { isBackendMode, isDevPreviewEnabled } from './env';
import {
  CalendarRoute,
  ClientsRoute,
  HomeRoute,
  ReportsRoute,
  RoutesRoute,
  ServicesRoute,
  SessionLayout,
  VisitRoute,
} from './session/SessionPages';

function HomeAccess() {
  if (!isDevPreviewEnabled()) {
    return <Navigate to="/kirjaudu" replace />;
  }

  return <AppLayout />;
}

// The static check lets the production build drop the preview pages and their demo data.
function renderPreviewRoutes() {
  if (import.meta.env.PROD) {
    return null;
  }
  if (isBackendMode()) {
    return null;
  }

  // Sujuvast 1.0 uses only the alias profile. The business client views wait for 2.0 and are
  // shown only in a development preview that asks for them.
  let clientsElement = <AliasClientsPage gateway={previewAliasClientGateway} />;
  if (isBusinessPreviewEnabled()) {
    clientsElement = <ClientsPage clientGateway={previewClientGateway} serviceGateway={previewServiceGateway} />;
  }

  return (
    <Route element={<HomeAccess />}>
      <Route path="/etusivu" element={<HomePage gateway={previewHomeGateway} />} />
      <Route
        path="/luo-kaynti"
        element={<VisitPage gateway={previewVisitGateway} calendarGateway={previewVisitCalendarGateway} receiptGateway={previewReceiptGateway} />}
      />
      <Route path="/kaynnit" element={<VisitsPage gateway={previewVisitCalendarGateway} />} />
      <Route path="/asiakkaat/*" element={clientsElement} />
      <Route path="/palvelut/*" element={<ServicesPage gateway={previewServiceGateway} />} />
      <Route path="/reitit/*" element={<RoutesPage gateway={previewRouteGateway} />} />
      <Route path="/kuitit" element={<ReceiptsPage gateway={previewReceiptGateway} />} />
      <Route path="/raportit" element={<ReportsPage gateway={previewReportGateway} />} />
    </Route>
  );
}

// The pages of a signed-in session with the HTTP gateways: always in production, and in
// development only when the real backend is asked for.
function renderBusinessRoutes() {
  if (!isBackendMode()) {
    return null;
  }
  return (
    <Route element={<SessionLayout />}>
      <Route path="/etusivu" element={<HomeRoute />} />
      <Route path="/luo-kaynti" element={<VisitRoute />} />
      <Route path="/kaynnit" element={<CalendarRoute />} />
      <Route path="/asiakkaat/*" element={<ClientsRoute />} />
      <Route path="/palvelut/*" element={<ServicesRoute />} />
      <Route path="/reitit/*" element={<RoutesRoute />} />
      <Route path="/raportit" element={<ReportsRoute />} />
    </Route>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      {/* The public pages: open to everyone, also in production, with no request to the server. */}
      <Route element={<PublicLayout />}>
        <Route path="/" element={<PublicHomePage />} />
        <Route path="/esittely" element={<PublicIntroPage />} />
        <Route path="/tietosuoja" element={<PublicPrivacyPage />} />
      </Route>
      <Route element={<AuthLayout />}>
        <Route path="/kirjaudu" element={<LoginPage />} />
        <Route path="/kutsu" element={<InvitationPage />} />
      </Route>
      {renderPreviewRoutes()}
      {renderBusinessRoutes()}
      <Route path="*" element={<Navigate to="/kirjaudu" replace />} />
    </Routes>
  );
}
