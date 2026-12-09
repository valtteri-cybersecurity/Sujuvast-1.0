import { Navigate, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../features/auth/LoginPage';
import { HomePage } from '../features/home/HomePage';
import { VisitPage } from '../features/visits/VisitPage';
import { AppLayout } from '../layouts/AppLayout';
import { PublicLayout } from '../layouts/PublicLayout';
import { previewVisitGateway } from '../mocks/visitFixtures';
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

  return (
    <Route element={<HomeAccess />}>
      <Route path="/etusivu" element={<HomePage />} />
      <Route path="/luo-kaynti" element={<VisitPage gateway={previewVisitGateway} />} />
    </Route>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/kirjaudu" replace />} />
      <Route element={<PublicLayout />}>
        <Route path="/kirjaudu" element={<LoginPage />} />
      </Route>
      {renderPreviewRoutes()}
      <Route path="*" element={<Navigate to="/kirjaudu" replace />} />
    </Routes>
  );
}
