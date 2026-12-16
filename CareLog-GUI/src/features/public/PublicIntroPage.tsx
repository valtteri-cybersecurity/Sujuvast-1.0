import { useEffect } from 'react';
import { Check, LogIn } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { useSession } from '../../app/session/sessionState';
import { introEaseOfUse, introFeatures, introSteps } from './introContent';

export const SECURITY_SECTION_ID = 'tietoturva';

/**
 * The public introduction page (GUI-PUBLIC-02A): how Sujuvast eases the working day. The
 * security section is a placeholder for the content of GUI-PUBLIC-02B. Static content only.
 */
export function PublicIntroPage() {
  const session = useSession();
  const location = useLocation();
  let entryPath = '/kirjaudu';
  let entryLabel = 'Kirjaudu sisään';
  if (session && session.state.status === 'ready') {
    entryPath = '/etusivu';
    entryLabel = 'Siirry sovellukseen';
  }

  // A link to /esittely#tietoturva opens the security section.
  useEffect(() => {
    if (location.hash === `#${SECURITY_SECTION_ID}`) {
      document.getElementById(SECURITY_SECTION_ID)?.scrollIntoView?.();
    }
  }, [location.hash]);

  const steps = [];
  for (let index = 0; index < introSteps.length; index += 1) {
    const step = introSteps[index];
    steps.push(
      <li key={step.title} className="intro-step">
        <span className="intro-step__number" aria-hidden="true">
          {index + 1}
        </span>
        <h3 className="intro-step__title">{step.title}</h3>
        <p className="intro-step__text">{step.text}</p>
      </li>,
    );
  }

  const features = [];
  for (const feature of introFeatures) {
    const Icon = feature.icon;
    const points = [];
    for (const point of feature.points) {
      let pointStatus = null;
      if (point.status) {
        pointStatus = <span className="intro-feature__status">{point.status}</span>;
      }
      points.push(
        <li key={point.text}>
          <Check aria-hidden="true" />
          <span>
            {point.text}
            {pointStatus}
          </span>
        </li>,
      );
    }
    let status = null;
    if (feature.status) {
      status = <span className="intro-feature__status">{feature.status}</span>;
    }
    features.push(
      <li key={feature.title} className="intro-feature">
        <span className="feature-card__icon" aria-hidden="true">
          <Icon />
        </span>
        <div className="intro-feature__body">
          <h3 className="feature-card__title">
            {feature.title}
            {status}
          </h3>
          <ul className="intro-feature__points">{points}</ul>
        </div>
      </li>,
    );
  }

  const ease = [];
  for (const item of introEaseOfUse) {
    ease.push(
      <li key={item}>
        <Check aria-hidden="true" />
        {item}
      </li>,
    );
  }

  return (
    <div className="public-intro">
      <section className="public-intro__hero" aria-labelledby="intro-title">
        <h1 id="intro-title" className="public-hero__title">
          Näin Sujuvast helpottaa arkea
        </h1>
        <p className="public-hero__lead">
          Käynnit, viikko, matkat ja raportit samassa paikassa. Vähemmän muistilappuja ja enemmän aikaa itse työlle.
        </p>
      </section>

      <section className="public-features" aria-labelledby="intro-day-title">
        <h2 id="intro-day-title" className="public-features__title">
          Työpäivä Sujuvastin kanssa
        </h2>
        <ol className="intro-steps">{steps}</ol>
      </section>

      <section className="public-features" aria-labelledby="intro-features-title">
        <h2 id="intro-features-title" className="public-features__title">
          Toiminnot
        </h2>
        <ul className="public-features__grid intro-features">{features}</ul>
      </section>

      <section className="public-features" aria-labelledby="intro-ease-title">
        <h2 id="intro-ease-title" className="public-features__title">
          Helppo käyttää
        </h2>
        <ul className="intro-ease">{ease}</ul>
      </section>

      <section id={SECURITY_SECTION_ID} className="public-features intro-security" aria-labelledby="intro-security-title" tabIndex={-1}>
        <h2 id="intro-security-title" className="public-features__title">
          Tietoturva
        </h2>
        <p className="intro-security__placeholder">Tietoturvaosion sisältö julkaistaan pian.</p>
      </section>

      <section className="public-promise intro-cta" aria-label="Aloita">
        <Link to={entryPath} className="public-button public-button--primary">
          <LogIn aria-hidden="true" />
          {entryLabel}
        </Link>
      </section>
    </div>
  );
}
