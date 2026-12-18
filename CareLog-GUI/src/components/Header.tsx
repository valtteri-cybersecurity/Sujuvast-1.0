import { Menu } from 'lucide-react';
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
