import { Link } from 'react-router-dom';
import { PrivacyStatementDraft } from './PrivacyStatementDraft';

// The static check lets the production build drop the statement draft (GUI-PUBLIC-03B gate).
function renderStatement() {
  if (import.meta.env.PROD) {
    return <p className="privacy-block__text">Tietosuojaseloste julkaistaan ennen palvelun käyttöönottoa.</p>;
  }
  return <PrivacyStatementDraft />;
}

/** The public privacy page (GUI-PUBLIC-03A). Open without sign-in; static content only. */
export function PublicPrivacyPage() {
  return (
    <article className="public-privacy" aria-labelledby="privacy-title">
      <h1 id="privacy-title" className="public-hero__title">
        Yksityisyytesi on tärkeä.
      </h1>
      <p className="public-hero__lead">
        Tällä sivulla kerromme Sujuvastin henkilötietojen käsittelystä, tietojen käyttötarkoituksista sekä
        henkilötietojen käsittelyyn liittyvistä oikeuksista.
      </p>
      {renderStatement()}
      <p className="privacy-security-link">
        Tietoturvan teknisestä toteutuksesta kerromme{' '}
        <Link to="/esittely#tietoturva">Esittely-sivun tietoturvaosiossa</Link>.
      </p>
    </article>
  );
}
