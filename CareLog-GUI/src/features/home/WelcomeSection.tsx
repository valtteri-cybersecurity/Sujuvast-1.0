import { House } from 'lucide-react';
import { GoldSwoop } from '../../assets/decorations/GoldSwoop';
import desktopWelcomeHeadingUrl from '../../assets/decorations/desktop-tervetuloa-heading.webp';
import { LilyDecoration } from '../../components/LilyDecoration';

export function WelcomeSection() {
  return (
    <>
      <section className="welcome-hero" aria-labelledby="desktop-welcome-title">
        <LilyDecoration variant="desktop-left" className="welcome-hero__lily welcome-hero__lily--left" />
        <div className="welcome-hero__content">
          <h1 id="desktop-welcome-title">
            <span className="sr-only">Tervetuloa</span>
            <img
              className="welcome-hero__heading-image"
              src={desktopWelcomeHeadingUrl}
              alt=""
              aria-hidden="true"
              decoding="async"
            />
          </h1>
          <p>Sujuvampaa arkea joka päivään.</p>
        </div>
        <LilyDecoration variant="desktop-right" className="welcome-hero__lily welcome-hero__lily--right" />
      </section>

      <div className="mobile-home-heading">
        <House aria-hidden="true" />
        <div>
          <h1>Etusivu</h1>
          <GoldSwoop className="brand-logo__swoop" />
        </div>
      </div>
      <section className="mobile-welcome" aria-labelledby="mobile-welcome-title">
        <div className="mobile-welcome__content">
          <h2 id="mobile-welcome-title">Tervetuloa!</h2>
          <p>Sujuvampaa arkea joka päivään.</p>
        </div>
        <LilyDecoration variant="mobile-welcome" className="mobile-welcome__lily" />
      </section>
    </>
  );
}
