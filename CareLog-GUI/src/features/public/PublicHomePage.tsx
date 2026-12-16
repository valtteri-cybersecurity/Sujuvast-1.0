import { BookOpen, Heart, LogIn } from 'lucide-react';
import { Link } from 'react-router-dom';
import { GoldSwoop } from '../../assets/decorations/GoldSwoop';
import { useSession } from '../../app/session/sessionState';
import { HeroDevice } from './HeroDevice';
import { SECURITY_LINE, publicFeatures } from './publicContent';

/** The public home page of Sujuvast. Static content only: no request, no stored data. */
export function PublicHomePage() {
  const session = useSession();
  let entryPath = '/kirjaudu';
  let entryLabel = 'Kirjaudu sisään';
  if (session && session.state.status === 'ready') {
    entryPath = '/etusivu';
    entryLabel = 'Siirry sovellukseen';
  }

  const cards = [];
  for (const feature of publicFeatures) {
    const Icon = feature.icon;
    let status = null;
    if (feature.status) {
      status = <span className="intro-feature__status">{feature.status}</span>;
    }
    cards.push(
      <li key={feature.title} className="feature-card">
        <span className="feature-card__icon" aria-hidden="true">
          <Icon />
        </span>
        <h3 className="feature-card__title">
          {feature.title}
          {status}
        </h3>
        <p className="feature-card__text">{feature.text}</p>
      </li>,
    );
  }

  return (
    <div className="public-home">
      <section className="public-hero" aria-labelledby="public-hero-title">
        <div className="public-hero__text">
          <h1 id="public-hero-title" className="public-hero__title">
            <span>Sujuvast helpottaa</span> <span>työpäivän hallintaa</span>
          </h1>
          <p className="public-hero__lead">
            Pidä käynnit, asiakkaat, reitit, kuitit ja raportit selkeästi yhdessä paikassa. Rauhallinen
            ja helppokäyttöinen näkymä auttaa arjessa ilman turhaa säätöä. <strong>{SECURITY_LINE}</strong>
          </p>
          <div className="public-hero__actions">
            <Link to={entryPath} className="public-button public-button--primary">
              <LogIn aria-hidden="true" />
              {entryLabel}
            </Link>
            <Link to="/esittely" className="public-button public-button--secondary">
              <BookOpen aria-hidden="true" />
              Tutustu esittelyyn
            </Link>
          </div>
        </div>
        <HeroDevice />
      </section>

      <div className="public-wave" aria-hidden="true">
        <GoldSwoop className="public-wave__image" />
      </div>

      <section className="public-features" aria-labelledby="public-features-title">
        <h2 id="public-features-title" className="public-features__title">
          Mitä Sujuvast tarjoaa?
        </h2>
        <ul className="public-features__grid">{cards}</ul>
      </section>

      <section className="public-promise" aria-label="Sujuvast lyhyesti">
        <Heart className="public-promise__heart" aria-hidden="true" />
        <span className="public-promise__divider" aria-hidden="true" />
        <div className="public-promise__body">
          <p className="public-promise__text">
            Helppokäyttöinen, suomalainen, suunniteltu modernit tietoturvauhat huomioiden.
          </p>
          <GoldSwoop className="public-promise__swoop" />
        </div>
      </section>
    </div>
  );
}
