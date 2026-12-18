import { useState } from 'react';
import { Menu, X } from 'lucide-react';
import { Link, NavLink } from 'react-router-dom';
import { useSession } from '../../app/session/sessionState';
import { BrandLogo } from '../../components/BrandLogo';

function FinnishFlag() {
  return (
    <svg className="public-nav__flag" viewBox="0 0 18 11" role="img" aria-label="Suomeksi">
      <rect width="18" height="11" fill="#ffffff" />
      <rect x="5" width="3" height="11" fill="#002f6c" />
      <rect y="4" width="18" height="3" fill="#002f6c" />
    </svg>
  );
}

function navLinkClass({ isActive }: { isActive: boolean }): string {
  if (isActive) {
    return 'public-nav__link public-nav__link--active';
  }
  return 'public-nav__link';
}

/**
 * The header of the public pages: the large logo and the burgundy navigation panel. On a narrow
 * screen the panel opens from a menu button. Nothing here asks the server: a person who already
 * signed in during this visit (the session in memory) is offered the app instead of the sign-in.
 */
export function PublicHeader() {
  const [open, setOpen] = useState(false);
  const session = useSession();
  let entryPath = '/kirjaudu';
  let entryLabel = 'Kirjaudu sisään';
  if (session && session.state.status === 'ready') {
    entryPath = '/etusivu';
    entryLabel = 'Siirry sovellukseen';
  }

  let navigationClass = 'public-nav';
  if (open) {
    navigationClass = 'public-nav public-nav--open';
  }
  let toggleIcon = <Menu aria-hidden="true" />;
  if (open) {
    toggleIcon = <X aria-hidden="true" />;
  }

  function close() {
    setOpen(false);
  }

  return (
    <header className="public-header">
      <Link to="/" className="public-header__brand" aria-label="Sujuvast, etusivu" onClick={close}>
        <BrandLogo variant="burgundy" />
      </Link>
      <button
        type="button"
        className="public-header__toggle"
        aria-expanded={open}
        aria-controls="public-navigation"
        onClick={() => setOpen(!open)}
      >
        {toggleIcon}
        <span>Valikko</span>
      </button>
      <nav id="public-navigation" className={navigationClass} aria-label="Sivuston valikko">
        <FinnishFlag />
        <ul className="public-nav__list">
          <li>
            <NavLink to="/" end className={navLinkClass} onClick={close}>
              Etusivu
            </NavLink>
          </li>
          <li>
            <NavLink to="/esittely" className={navLinkClass} onClick={close}>
              Esittely
            </NavLink>
          </li>
          <li>
            <NavLink to="/tietosuoja" className={navLinkClass} onClick={close}>
              Tietosuoja
            </NavLink>
          </li>
          <li>
            <Link to={entryPath} className="public-nav__link public-nav__link--entry" onClick={close}>
              {entryLabel}
            </Link>
          </li>
        </ul>
      </nav>
    </header>
  );
}
