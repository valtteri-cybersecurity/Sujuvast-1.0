import {
  authenticatedPrimaryItems,
  authenticatedSecondaryItems,
  publicNavigationItems,
} from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';
import { BrandLogo } from './BrandLogo';
import { LilyDecoration } from './LilyDecoration';
import { NavItem } from './NavItem';

interface DesktopSidebarProps {
  variant: 'public' | 'authenticated';
  activeItemId: string;
  onNavigate: (item: NavigationItem) => void;
}

export function DesktopSidebar({ variant, activeItemId, onNavigate }: DesktopSidebarProps) {
  const isPublic = variant === 'public';
  let items = authenticatedPrimaryItems;
  let navigationLabel = 'Päänavigaatio';
  const logoVariant: 'gold' | 'burgundy' = 'gold';
  if (isPublic) {
    items = publicNavigationItems;
    navigationLabel = 'Julkisen sisällön navigaatio';
  }

  let secondaryNavigation = null;
  let decoration = null;
  if (isPublic) {
    decoration = <LilyDecoration variant="sidebar-bottom" className="desktop-sidebar__lily" />;
  } else {
    secondaryNavigation = (
      <nav className="desktop-sidebar__secondary" aria-label="Asetukset ja uloskirjautuminen">
        <div className="desktop-sidebar__divider" aria-hidden="true" />
        <ul className="desktop-sidebar__list">
          {authenticatedSecondaryItems.map((item) => (
            <li key={item.id}>
              <NavItem item={item} onSelect={onNavigate} />
            </li>
          ))}
        </ul>
      </nav>
    );
  }

  return (
    <aside className={`desktop-sidebar desktop-sidebar--${variant}`}>
      <div className="desktop-sidebar__brand">
        <BrandLogo variant={logoVariant} />
      </div>
      <nav aria-label={navigationLabel}>
        <ul className="desktop-sidebar__list">
          {items.map((item) => (
            <li key={item.id}>
              <NavItem
                item={item}
                active={item.id === activeItemId}
                variant={variant}
                onSelect={onNavigate}
              />
            </li>
          ))}
        </ul>
      </nav>
      {secondaryNavigation}
      {decoration}
    </aside>
  );
}
