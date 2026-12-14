import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { LockKeyhole, UserRound } from 'lucide-react';
import { BrandLogo } from '../../components/BrandLogo';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { PasswordInput } from '../../components/PasswordInput';
import { TextInput } from '../../components/TextInput';
import { invitationApi, isInvitationFailure, type EnrollmentResponse, type InvitationSummary } from '../../api/invitationApi';

type InvitationStage = 'checking' | 'details' | 'authenticator' | 'code' | 'recovery' | 'existing' | 'error';

const INVALID_INVITATION = 'Kutsu ei ole voimassa tai sitä ei voi käyttää.';
const GENERIC_ERROR = 'Palvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.';

function readInvitationToken(): string {
  const token = window.location.hash.startsWith('#t=') ? window.location.hash.slice(3) : '';
  window.history.replaceState(window.history.state, document.title, `${window.location.pathname}${window.location.search}`);
  return token;
}

function isCode(value: string): boolean {
  if (value.length !== 6) {
    return false;
  }
  for (const character of value) {
    if (character < '0' || character > '9') {
      return false;
    }
  }
  return true;
}

export function InvitationPage() {
  const navigate = useNavigate();
  const [stage, setStage] = useState<InvitationStage>('checking');
  const [summary, setSummary] = useState<InvitationSummary | null>(null);
  const [token, setToken] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [passwordAgain, setPasswordAgain] = useState('');
  const [code, setCode] = useState('');
  const [enrollment, setEnrollment] = useState<EnrollmentResponse | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [message, setMessage] = useState('');

  useEffect(() => {
    const invitationToken = readInvitationToken();
    setToken(invitationToken);
    if (!invitationToken) {
      setStage('error');
      setMessage(INVALID_INVITATION);
      return;
    }
    invitationApi.inspect(invitationToken).then((result) => {
      setSummary(result);
      if (result.flow === 'existing_account') {
        setStage('existing');
      } else {
        setStage('details');
      }
    }).catch((error: unknown) => {
      setStage('error');
      if (isInvitationFailure(error)) {
        setMessage(INVALID_INVITATION);
      } else {
        setMessage(GENERIC_ERROR);
      }
    });
  }, []);

  async function submitDetails(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage('');
    if (!displayName.trim() || password.length < 1 || password !== passwordAgain) {
      setMessage('Tarkista nimi ja salasanat.');
      return;
    }
    try {
      await invitationApi.redeem(token, displayName.trim(), password);
      const nextEnrollment = await invitationApi.beginAuthenticator();
      setEnrollment(nextEnrollment);
      setStage('authenticator');
    } catch (error) {
      setMessage(isInvitationFailure(error) ? INVALID_INVITATION : GENERIC_ERROR);
    }
  }

  async function submitCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage('');
    if (!enrollment || !isCode(code)) {
      setMessage('Syötä kuusinumeroinen koodi.');
      return;
    }
    try {
      const codes = await invitationApi.completeAuthenticator(enrollment.authenticator_id, code);
      setRecoveryCodes(codes);
      setStage('recovery');
    } catch (error) {
      setMessage(isInvitationFailure(error) ? INVALID_INVITATION : GENERIC_ERROR);
    }
  }

  let content = <p>Valmistellaan kutsua…</p>;
  if (stage === 'details') {
    content = (
      <form className="invitation-form" onSubmit={submitDetails}>
        <p>{summary?.organization_name ? `Kutsu työtilaan ${summary.organization_name}.` : 'Sinut on kutsuttu Sujuvastiin.'}</p>
        <label htmlFor="invitation-name">Nimi</label>
        <TextInput icon={UserRound} id="invitation-name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} autoComplete="name" required />
        <label htmlFor="invitation-password">Salasana</label>
        <PasswordInput id="invitation-password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" required />
        <label htmlFor="invitation-password-again">Salasana uudelleen</label>
        <PasswordInput id="invitation-password-again" value={passwordAgain} onChange={(event) => setPasswordAgain(event.target.value)} autoComplete="new-password" required />
        <label className="invitation-check"><input type="checkbox" required /> Hyväksyn käyttöehdot ja <a href="/tietosuoja">tietosuojaselosteen</a>.</label>
        <Button type="submit" fullWidth>Jatka</Button>
      </form>
    );
  }
  if (stage === 'authenticator' && enrollment) {
    content = (
      <div className="invitation-setup">
        <p>Ota todennussovellus käyttöön. Syötä sovellukseen alla näkyvä avain tai kopioi käyttöönottolinkki puhelimeesi.</p>
        <p className="invitation-secret"><strong>Manuaalinen avain</strong><br />{enrollment.seed_text}</p>
        <a className="button button--secondary button--full-width" href={enrollment.provisioning_uri}>Avaa käyttöönottolinkki puhelimessa</a>
        <details><summary>Näytä käyttöönottolinkki</summary><p className="invitation-uri">{enrollment.provisioning_uri}</p></details>
        <Button fullWidth onClick={() => setStage('code')}>Olen lisännyt tilin sovellukseen</Button>
      </div>
    );
  }
  if (stage === 'code') {
    content = (
      <form className="invitation-form" onSubmit={submitCode}>
        <p>Syötä todennussovelluksen kuusinumeroinen koodi.</p>
        <label htmlFor="invitation-code">Todennuskoodi</label>
        <TextInput icon={LockKeyhole} id="invitation-code" value={code} onChange={(event) => setCode(event.target.value)} inputMode="numeric" autoComplete="one-time-code" maxLength={6} required />
        <Button type="submit" fullWidth>Vahvista MFA</Button>
      </form>
    );
  }
  if (stage === 'recovery') {
    content = (
      <div className="invitation-setup">
        <p>Tallenna palautuskoodit turvalliseen paikkaan. Ne näytetään vain tämän kerran.</p>
        <ul className="recovery-codes">{recoveryCodes.map((item) => <li key={item}>{item}</li>)}</ul>
        <Button fullWidth onClick={() => navigate('/kirjaudu')}>Siirry kirjautumiseen</Button>
      </div>
    );
  }
  if (stage === 'existing') {
    content = <div><p>Tämä kutsu liitetään olemassa olevaan tiliisi.</p><Button fullWidth onClick={() => navigate('/kirjaudu', { state: { invitationToken: token } })}>Siirry kirjautumiseen</Button></div>;
  }
  if (stage === 'error') {
    content = <div><p role="alert">{message}</p><Button fullWidth onClick={() => navigate('/kirjaudu')}>Siirry kirjautumiseen</Button></div>;
  }

  return (
    <div className="login-page invitation-page">
      <Card className="login-card invitation-card" labelledBy="invitation-title">
        <div className="login-card__brand"><BrandLogo variant="burgundy" /></div>
        <h1 id="invitation-title">Tervetuloa Sujuvastiin</h1>
        {message && stage !== 'error' && <p className="invitation-error" role="alert">{message}</p>}
        {content}
      </Card>
    </div>
  );
}
