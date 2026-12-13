import { ArrowRight, LogIn } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { isDemoBuild, isDevPreviewEnabled } from '../../app/env';
import mobileLoginHeadingUrl from '../../assets/decorations/mobile-kirjaudu-heading.webp';
import { BrandLogo } from '../../components/BrandLogo';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { LoginForm } from './LoginForm';

export function LoginPage() {
  const navigate = useNavigate();
  let previewButton = null;
  if (!import.meta.env.PROD && isDevPreviewEnabled()) {
    previewButton = (
      <Button
        variant="utility"
        className="login-card__preview"
        data-testid="dev-preview-button"
        onClick={() => navigate('/etusivu')}
      >
        Kehitysesikatselu: Siirry etusivulle (synteettinen data)
      </Button>
    );
  }

  // The demo build replaces the credential fields with an entry button. The static mode check
  // lets other builds drop the button.
  let signIn = <LoginForm />;
  if (import.meta.env.MODE === 'demo' && isDemoBuild()) {
    signIn = (
      <Button
        icon={LogIn}
        trailingIcon={ArrowRight}
        fullWidth
        className="login-form__submit"
        data-testid="demo-entry-button"
        onClick={() => navigate('/etusivu')}
      >
        Tutustu esittelyversioon
      </Button>
    );
  }

  return (
    <div className="login-page">
      <Card className="login-card" labelledBy="login-title">
        <div className="login-card__brand">
          <BrandLogo variant="burgundy" />
        </div>
        <div className="login-card__desktop-intro">
          <h1 id="login-title">Tervetuloa!</h1>
          <p>Kirjaudu sisään tilillesi.</p>
        </div>
        <div className="login-card__mobile-intro">
          <h1 id="mobile-login-title">
            <span className="sr-only">Kirjaudu</span>
            <img
              className="login-card__mobile-heading-image"
              src={mobileLoginHeadingUrl}
              alt=""
              aria-hidden="true"
              decoding="async"
            />
          </h1>
          <p>Tervetuloa takaisin Sujuvasti arkeen.</p>
        </div>
        {signIn}
      </Card>
      {previewButton}
    </div>
  );
}
