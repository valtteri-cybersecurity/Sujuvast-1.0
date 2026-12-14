import { Navigate, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../features/auth/LoginPage';
import { VisitsPage } from '../features/calendar/VisitsPage';
import { AliasClientsPage } from '../features/clients/alias/AliasClientsPage';
import { ClientsPage } from '../features/clients/ClientsPage';
import { HomePage } from '../features/home/HomePage';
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
} from '../mocks/visitFixtures';
import { previewAliasClientGateway } from '../mocks/aliasFixtures';
import { previewHomeGateway } from '../mocks/homeData';
import { previewReceiptGateway } from '../mocks/receiptPreview';
import { previewReportGateway } from '../mocks/reportPreview';
import { isBusinessPreviewEnabled } from './clientProfile';
import { isDevPreviewEnabled } from './env';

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
        element={
          <VisitPage
            gateway={previewVisitGateway}
            calendarGateway={previewVisitCalendarGateway}
            receiptGateway={previewReceiptGateway}
          />
        }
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

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/kirjaudu" replace />} />
      <Route element={<AuthLayout />}>
        <Route path="/kirjaudu" element={<LoginPage />} />
      </Route>
      {renderPreviewRoutes()}
      <Route path="*" element={<Navigate to="/kirjaudu" replace />} />
    </Routes>
  );
}
