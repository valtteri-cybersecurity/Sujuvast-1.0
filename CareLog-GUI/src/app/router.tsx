import { Navigate, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../features/auth/LoginPage';
import { HomePage } from '../features/home/HomePage';
import { AppLayout } from '../layouts/AppLayout';
import { PublicLayout } from '../layouts/PublicLayout';
import { isDevPreviewEnabled } from './env';

function HomeAccess() {
  if (!isDevPreviewEnabled()) {
    return <Navigate to="/kirjaudu" replace />;
  }

  return <AppLayout />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/kirjaudu" replace />} />
      <Route element={<PublicLayout />}>
        <Route path="/kirjaudu" element={<LoginPage />} />
      </Route>
      <Route element={<HomeAccess />}>
        <Route path="/etusivu" element={<HomePage />} />
      </Route>
      <Route path="*" element={<Navigate to="/kirjaudu" replace />} />
    </Routes>
  );
}
