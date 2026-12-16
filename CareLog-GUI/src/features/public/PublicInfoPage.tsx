import { Link } from 'react-router-dom';

interface PublicInfoPageProps {
  title: string;
}

/** A public page whose content comes in a later task. */
export function PublicInfoPage({ title }: PublicInfoPageProps) {
  return (
    <section className="public-info" aria-labelledby="public-info-title">
      <h1 id="public-info-title" className="public-info__title">
        {title}
      </h1>
      <p className="public-info__text">Sisältö julkaistaan pian.</p>
      <Link to="/" className="public-button public-button--secondary">
        Takaisin etusivulle
      </Link>
    </section>
  );
}
