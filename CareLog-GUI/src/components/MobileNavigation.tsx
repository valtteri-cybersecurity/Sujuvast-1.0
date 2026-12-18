import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { authenticatedPrimaryItems, authenticatedSecondaryItems } from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';
import { BrandLogo } from './BrandLogo';
import { NavItem } from './NavItem';

interface MobileNavigationProps {
  open: boolean;
  activeItemId: string;
  onClose: () => void;
  onNavigate: (item: NavigationItem) => void;
}

export function MobileNavigation({ open, activeItemId, onClose, onNavigate }: MobileNavigationProps) {
  const panelRef = useRef<HTMLElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) {
      return undefined;
    }

    const previouslyFocused = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    closeButtonRef.current?.focus();

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }

      if (event.key !== 'Tab' || !panelRef.current) {
        return;
      }

      const focusableElements = panelRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusableElements.length === 0) {
        return;
      }

      const firstElement = focusableElements[0];
      const lastElement = focusableElements[focusableElements.length - 1];
      if (event.shiftKey && document.activeElement === firstElement) {
        event.preventDefault();
        lastElement.focus();
      } else if (!event.shiftKey && document.activeElement === lastElement) {
        event.preventDefault();
        firstElement.focus();
      }
    }

    document.addEventListener('keydown', handleKeyDown);

    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.body.style.overflow = previousOverflow;
      previouslyFocused?.focus();
    };
  }, [open, onClose]);

  if (!open) {
    return null;
  }

  function handleNavigate(item: NavigationItem) {
    onNavigate(item);
    onClose();
  }

  const settingsItem = authenticatedSecondaryItems[0];
  const logoutItem = authenticatedSecondaryItems[1];

  return (
    <div className="mobile-drawer-layer">
      <div className="mobile-drawer__backdrop" onClick={onClose} aria-hidden="true" />
      <aside
        className="mobile-drawer"
        id="mobile-navigation"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="Päävalikko"
      >
        <button
          type="button"
          className="mobile-drawer__close"
          aria-label="Sulje valikko"
          onClick={onClose}
          ref={closeButtonRef}
        >
          <X aria-hidden="true" />
        </button>
        <BrandLogo variant="gold" className="mobile-drawer__brand" />
        <nav aria-label="Mobiilinavigaatio">
          <ul className="mobile-drawer__list">
            {authenticatedPrimaryItems.map((item) => (
              <li key={item.id}>
                <NavItem
                  item={item}
                  active={item.id === activeItemId}
                  variant="drawer"
                  onSelect={handleNavigate}
                />
              </li>
            ))}
            <li>
              <NavItem item={settingsItem} variant="drawer" onSelect={handleNavigate} />
            </li>
          </ul>
          <div className="mobile-drawer__divider" aria-hidden="true" />
          <NavItem item={logoutItem} variant="drawer" onSelect={handleNavigate} />
        </nav>
      </aside>
    </div>
  );
}
