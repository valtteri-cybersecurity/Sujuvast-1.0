import { Navigate, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../features/auth/LoginPage';
import { VisitsPage } from '../features/calendar/VisitsPage';
import { ClientsPage } from '../features/clients/ClientsPage';
import { HomePage } from '../features/home/HomePage';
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
import { previewReportGateway } from '../mocks/reportPreview';
import { isDemoBuild, isDevPreviewEnabled } from './env';

function HomeAccess() {
  if (!isDevPreviewEnabled() && !isDemoBuild()) {
    return <Navigate to="/kirjaudu" replace />;
  }

  return <AppLayout />;
}

// The static check lets the production build drop the preview pages and their demo data. Only
// the separate demo build (Vite mode "demo") keeps them.
function renderPreviewRoutes() {
  if (import.meta.env.PROD && import.meta.env.MODE !== 'demo') {
    return null;
  }

  return (
    <Route element={<HomeAccess />}>
      <Route path="/etusivu" element={<HomePage />} />
      <Route
        path="/luo-kaynti"
        element={<VisitPage gateway={previewVisitGateway} calendarGateway={previewVisitCalendarGateway} />}
      />
      <Route path="/kaynnit" element={<VisitsPage gateway={previewVisitCalendarGateway} />} />
      <Route
        path="/asiakkaat/*"
        element={<ClientsPage clientGateway={previewClientGateway} serviceGateway={previewServiceGateway} />}
      />
      <Route path="/palvelut/*" element={<ServicesPage gateway={previewServiceGateway} />} />
      <Route path="/reitit/*" element={<RoutesPage gateway={previewRouteGateway} />} />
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
