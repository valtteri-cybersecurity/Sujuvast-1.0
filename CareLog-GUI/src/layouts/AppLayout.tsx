import { useCallback, useRef, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { BottomNavigation } from '../components/BottomNavigation';
import { DesktopSidebar } from '../components/DesktopSidebar';
import { Header, UtilityBar } from '../components/Header';
import { MobileNavigation } from '../components/MobileNavigation';
import { PageContainer } from '../components/PageContainer';
import { StatusBanner } from '../components/StatusBanner';
import { useCompactLayout } from '../hooks/useCompactLayout';
import { getUnavailableMessage } from '../navigation/navigationConfig';
import type { LayoutOutletContext, NavigationItem } from '../types/navigation';

export function AppLayout() {
  const navigate = useNavigate();
  const isVisitView = useLocation().pathname === '/luo-kaynti';
  let activeItemId = 'home';
  if (isVisitView) {
    activeItemId = '';
  }
  const isCompact = useCompactLayout();
  const noticeRef = useRef<HTMLDivElement>(null);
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

  // The bar is used from anywhere on the page, so bring its feedback into view.
  function handleBottomNavigate(item: NavigationItem) {
    handleNavigate(item);
    window.requestAnimationFrame(() => noticeRef.current?.scrollIntoView?.({ block: 'nearest' }));
  }

  let bottomNavigation = null;
  let shellClassName = 'app-shell';
  if (isCompact) {
    shellClassName = 'app-shell app-shell--compact';
    // The visit view gives the whole height to its form and relies on the header menu.
    if (!isVisitView) {
      shellClassName = 'app-shell app-shell--compact app-shell--bottom-nav';
      // No view that shows the bar is one of its destinations yet.
      bottomNavigation = <BottomNavigation activeItemId="" onNavigate={handleBottomNavigate} />;
    }
  }

  let statusMessage = null;
  if (notice) {
    statusMessage = (
      <div className="layout-notice" ref={noticeRef}>
        <StatusBanner message={notice} onDismiss={() => setNotice('')} />
      </div>
    );
  }

  const outletContext: LayoutOutletContext = { notify };

  return (
    <div className={shellClassName}>
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <DesktopSidebar variant="authenticated" activeItemId={activeItemId} onNavigate={handleNavigate} />
      <Header variant="authenticated" onMenuOpen={openMenu} menuOpen={isMenuOpen} showLily={isVisitView} />
      <div className="app-workspace">
        <div className="app-workspace__utility">
          <UtilityBar onNavigate={handleNavigate} />
        </div>
        <PageContainer className="app-page">
          {statusMessage}
          <Outlet context={outletContext} />
        </PageContainer>
      </div>
      {bottomNavigation}
      <MobileNavigation
        open={isMenuOpen}
        activeItemId={activeItemId}
        onClose={closeMenu}
        onNavigate={handleNavigate}
      />
    </div>
  );
}
