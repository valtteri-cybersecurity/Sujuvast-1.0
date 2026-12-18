import { House, Sun } from 'lucide-react';
import { GoldSwoop } from '../../assets/decorations/GoldSwoop';
import { LilyDecoration } from '../../components/LilyDecoration';

/** The greeting of the home page, as in the laptop screen of the public home page. */
export function WelcomeSection() {
  return (
    <>
      <section className="home-greeting" aria-labelledby="desktop-welcome-title">
        <Sun className="home-greeting__icon" aria-hidden="true" />
        <div className="home-greeting__text">
          <h1 id="desktop-welcome-title">Tervetuloa</h1>
          <p>Tässä päivän tilanne yhdellä silmäyksellä.</p>
        </div>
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
