import { useState } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import { DesktopSidebar } from '../components/DesktopSidebar';
import { Header } from '../components/Header';
import { LilyDecoration } from '../components/LilyDecoration';
import { PageContainer } from '../components/PageContainer';
import { StatusBanner } from '../components/StatusBanner';
import { getUnavailableMessage } from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';

export function PublicLayout() {
  const navigate = useNavigate();
  const [notice, setNotice] = useState('');

  function handleNavigate(item: NavigationItem) {
    if (item.implemented && item.path) {
      navigate(item.path);
      return;
    }
    setNotice(getUnavailableMessage(item.label));
  }

  let statusMessage = null;
  if (notice) {
    statusMessage = (
      <div className="layout-notice">
        <StatusBanner message={notice} onDismiss={() => setNotice('')} />
      </div>
    );
  }

  return (
    <div className="public-shell">
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <DesktopSidebar variant="public" activeItemId="home" onNavigate={handleNavigate} />
      <Header variant="public" />
      <div className="public-workspace">
        <PageContainer className="public-page">
          <LilyDecoration
            variant="login-top-left"
            mobileVariant="mobile-bottom-left"
            className="public-page__lily public-page__lily--top"
          />
          <LilyDecoration
            variant="login-bottom-right"
            mobileVariant="mobile-bottom-right"
            className="public-page__lily public-page__lily--bottom"
          />
          {statusMessage}
          <Outlet />
        </PageContainer>
      </div>
    </div>
  );
}
