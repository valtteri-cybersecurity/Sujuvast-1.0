import { Outlet } from 'react-router-dom';
import { BrandLogo } from '../../components/BrandLogo';
import { PublicHeader } from './PublicHeader';

/** The frame of the public pages. They make no request to the server and set no cookie. */
export function PublicLayout() {
  return (
    <div className="public-shell">
      <a className="skip-link" href="#main-content">
        Siirry sisältöön
      </a>
      <PublicHeader />
      <main id="main-content" className="public-main" tabIndex={-1}>
        <Outlet />
      </main>
      <footer className="public-footer">
        <BrandLogo variant="gold" className="public-footer__brand" />
      </footer>
    </div>
  );
}
