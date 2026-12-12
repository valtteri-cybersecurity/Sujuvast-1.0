import { useState } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import { DemoNotice } from '../components/DemoNotice';
import { DesktopSidebar } from '../components/DesktopSidebar';
import { Header } from '../components/Header';
import { LilyDecoration } from '../components/LilyDecoration';
import { StatusBanner } from '../components/StatusBanner';
import { getUnavailableMessage } from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';

/**
 * The frame of the sign-in views: the public navigation, the lilies and a centred card. It has
 * no authenticated navigation and no top bar.
 */
export function AuthLayout() {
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
    <div className="auth-shell">
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <DesktopSidebar variant="public" activeItemId="home" onNavigate={handleNavigate} />
      <Header variant="public" />
      <div className="auth-workspace">
        <main id="main-content" className="auth-page" tabIndex={-1}>
          <LilyDecoration
            variant="login-top-left"
            mobileVariant="mobile-bottom-left"
            className="auth-page__lily auth-page__lily--top"
          />
          <LilyDecoration
            variant="login-bottom-right"
            mobileVariant="mobile-bottom-right"
            className="auth-page__lily auth-page__lily--bottom"
          />
          <DemoNotice />
          {statusMessage}
          <Outlet />
        </main>
      </div>
    </div>
  );
}
