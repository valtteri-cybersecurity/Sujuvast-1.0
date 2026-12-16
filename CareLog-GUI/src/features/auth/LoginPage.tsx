import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { isDevPreviewEnabled } from '../../app/env';
import { cancelScheduledInvitationClear, getInvitationToken, scheduleInvitationClear } from '../../app/invitationSecret';
import mobileLoginHeadingUrl from '../../assets/decorations/mobile-kirjaudu-heading.webp';
import { BrandLogo } from '../../components/BrandLogo';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { LoginForm } from './LoginForm';

export function LoginPage() {
  const navigate = useNavigate();
  const invitationToken = getInvitationToken();

  useEffect(() => {
    cancelScheduledInvitationClear();
    return () => {
      scheduleInvitationClear();
    };
  }, []);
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
        <LoginForm invitationToken={invitationToken} />
      </Card>
      {previewButton}
    </div>
  );
}
