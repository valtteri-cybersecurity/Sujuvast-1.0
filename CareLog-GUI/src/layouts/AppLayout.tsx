import { useCallback, useRef, useState } from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { BottomNavigation } from '../components/BottomNavigation';
import { DesktopSidebar } from '../components/DesktopSidebar';
import { Header } from '../components/Header';
import { MobileNavigation } from '../components/MobileNavigation';
import { StatusBanner } from '../components/StatusBanner';
import { TopBar } from '../components/TopBar';
import { useCompactLayout } from '../hooks/useCompactLayout';
import { getUnavailableMessage } from '../navigation/navigationConfig';
import type { LayoutOutletContext, LeaveGuard, NavigationItem } from '../types/navigation';
import { LayoutNoticeContext } from './LayoutNoticeContext';

/**
 * The app shell of every page after sign-in: the sidebar, the top bar and the main area on a
 * wide screen; the burgundy header, the menu and the bottom bar on a compact screen. Each page
 * places its content in the shared page container.
 */
interface AppLayoutProps {
  /** Ends the session on the server; true only when it was confirmed. The preview has none. */
  onSignOut?: () => Promise<boolean>;
}

const SIGN_OUT_FAILED = 'Uloskirjautuminen ei onnistunut. Yritä uudelleen.';

export function AppLayout({ onSignOut }: AppLayoutProps = {}) {
  const navigate = useNavigate();
  const pathname = useLocation().pathname;
  const isVisitView = pathname === '/luo-kaynti';
  let activeItemId = 'home';
  if (isVisitView) {
    activeItemId = 'visit';
  } else if (pathname.startsWith('/asiakkaat')) {
    activeItemId = 'customers';
  } else if (pathname.startsWith('/palvelut')) {
    activeItemId = 'services';
  } else if (pathname.startsWith('/kaynnit')) {
    activeItemId = 'week';
  } else if (pathname.startsWith('/reitit')) {
    activeItemId = 'routes';
  } else if (pathname.startsWith('/raportit')) {
    activeItemId = 'reports';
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

  // A page with unsaved changes asks before the navigation leaves it.
  const leaveGuard = useRef<LeaveGuard | null>(null);
  const setLeaveGuard = useCallback((guard: LeaveGuard | null) => {
    leaveGuard.current = guard;
  }, []);

  function handleNavigate(item: NavigationItem) {
    const guard = leaveGuard.current;
    if (guard && (item.action === 'logout' || (item.implemented && item.path))) {
      guard(() => navigateTo(item));
      return;
    }
    navigateTo(item);
  }

  function navigateTo(item: NavigationItem) {
    if (item.action === 'logout') {
      setNotice('');
      setIsMenuOpen(false);
      if (onSignOut) {
        void signOut(onSignOut);
        return;
      }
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

  // The view leaves only after the server ended the session; a failure is never shown as a
  // sign-out, so the user can try again.
  async function signOut(endSession: () => Promise<boolean>) {
    let confirmed = false;
    try {
      confirmed = await endSession();
    } catch {
      confirmed = false;
    }
    if (confirmed) {
      navigate('/kirjaudu', { replace: true });
      return;
    }
    setNotice(SIGN_OUT_FAILED);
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
      // Of the views that show the bar, the visits and the reports views are its destinations.
      let bottomActiveId = '';
      if (activeItemId === 'week' || activeItemId === 'reports') {
        bottomActiveId = activeItemId;
      }
      bottomNavigation = <BottomNavigation activeItemId={bottomActiveId} onNavigate={handleBottomNavigate} />;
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

  const outletContext: LayoutOutletContext = { notify, setLeaveGuard };

  return (
    <div className={shellClassName}>
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <DesktopSidebar variant="authenticated" activeItemId={activeItemId} onNavigate={handleNavigate} />
      <Header variant="authenticated" onMenuOpen={openMenu} menuOpen={isMenuOpen} showLily={isVisitView} />
      <div className="app-workspace">
        <TopBar onNavigate={handleNavigate} />
        <main id="main-content" className="app-page" tabIndex={-1}>
          <LayoutNoticeContext.Provider value={statusMessage}>
            <Outlet context={outletContext} />
          </LayoutNoticeContext.Provider>
        </main>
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
