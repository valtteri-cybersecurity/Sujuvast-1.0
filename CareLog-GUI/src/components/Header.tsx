import { Menu } from 'lucide-react';
import { utilityNavigationItems } from '../navigation/navigationConfig';
import type { NavigationItem } from '../types/navigation';
import { BrandLogo } from './BrandLogo';
import { LilyDecoration } from './LilyDecoration';

interface HeaderProps {
  variant: 'public' | 'authenticated';
  onMenuOpen?: () => void;
  menuOpen?: boolean;
  showLily?: boolean;
}

export function Header({ variant, onMenuOpen, menuOpen = false, showLily = false }: HeaderProps) {
  let menuButton = null;
  let decoration = null;
  if (variant === 'public') {
    decoration = <LilyDecoration variant="mobile-header" className="mobile-header__lily" />;
  } else {
    if (showLily) {
      decoration = <LilyDecoration variant="mobile-header" className="mobile-header__lily" />;
    }
    menuButton = (
      <button
        type="button"
        className="mobile-header__menu-button"
        aria-label="Avaa valikko"
        aria-controls="mobile-navigation"
        aria-expanded={menuOpen}
        onClick={onMenuOpen}
      >
        <Menu aria-hidden="true" />
      </button>
    );
  }

  return (
    <header className={`mobile-header mobile-header--${variant}`}>
      <BrandLogo variant="gold" className="mobile-header__brand" />
      {decoration}
      {menuButton}
    </header>
  );
}

interface UtilityBarProps {
  onNavigate: (item: NavigationItem) => void;
}

export function UtilityBar({ onNavigate }: UtilityBarProps) {
  return (
    <div className="utility-bar" aria-label="Pikatoiminnot">
      {utilityNavigationItems.map((item) => {
        const Icon = item.icon;
        const isTextAction = item.id === 'search' || item.id === 'help';
        const classes = ['utility-bar__action'];
        if (!isTextAction) {
          classes.push('utility-bar__action--icon');
        }

        return (
          <button
            type="button"
            className={classes.join(' ')}
            key={item.id}
            onClick={() => onNavigate(item)}
            aria-label={item.label}
          >
            <Icon aria-hidden="true" />
            {isTextAction && <span>{item.label}</span>}
          </button>
        );
      })}
    </div>
  );
}
