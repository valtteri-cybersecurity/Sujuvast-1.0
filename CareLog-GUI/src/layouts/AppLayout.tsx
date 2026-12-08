import { useCallback, useState } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import { DesktopSidebar } from '../components/DesktopSidebar';
import { Header, UtilityBar } from '../components/Header';
import { MobileNavigation } from '../components/MobileNavigation';
import { PageContainer } from '../components/PageContainer';
import { StatusBanner } from '../components/StatusBanner';
import { getUnavailableMessage } from '../navigation/navigationConfig';
import type { LayoutOutletContext, NavigationItem } from '../types/navigation';

export function AppLayout() {
  const navigate = useNavigate();
  const [notice, setNotice] = useState('');
  const [isMenuOpen, setIsMenuOpen] = useState(false);

  const closeMenu = useCallback(() => {
    setIsMenuOpen(false);
  }, []);

  const openMenu = useCallback(() => {
    setIsMenuOpen(true);
  }, []);

  const notify = useCallback((message: string) => {
    setNotice(message);
  }, []);

  function handleNavigate(item: NavigationItem) {
    if (item.action === 'logout') {
      setNotice('');
      setIsMenuOpen(false);
      navigate('/kirjaudu');
      return;
    }
    if (item.implemented && item.path) {
      setNotice('');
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

  const outletContext: LayoutOutletContext = { notify };

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <DesktopSidebar variant="authenticated" activeItemId="home" onNavigate={handleNavigate} />
      <Header variant="authenticated" onMenuOpen={openMenu} menuOpen={isMenuOpen} />
      <div className="app-workspace">
        <div className="app-workspace__utility">
          <UtilityBar onNavigate={handleNavigate} />
        </div>
        <PageContainer className="app-page">
          {statusMessage}
          <Outlet context={outletContext} />
        </PageContainer>
      </div>
      <MobileNavigation
        open={isMenuOpen}
        activeItemId="home"
        onClose={closeMenu}
        onNavigate={handleNavigate}
      />
    </div>
  );
}
