import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { LockKeyhole, UserRound } from 'lucide-react';
import QRCode from 'qrcode';
import {
  cancelScheduledInvitationClear,
  captureInvitationTokenFromLocation,
  clearInvitationToken,
  getInvitationToken,
  rememberInvitationDocuments,
  scheduleInvitationClear,
} from '../../app/invitationSecret';
import { BrandLogo } from '../../components/BrandLogo';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { PasswordInput } from '../../components/PasswordInput';
import { TextInput } from '../../components/TextInput';
import { invitationApi, isInvitationFailure, type EnrollmentResponse, type InvitationSummary } from '../../api/invitationApi';

type InvitationStage = 'checking' | 'details' | 'authenticator' | 'code' | 'recovery' | 'existing' | 'error';

const INVALID_INVITATION = 'Kutsu ei ole voimassa tai sitä ei voi käyttää.';
const GENERIC_ERROR = 'Palvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.';
const DOCUMENTS_UNAVAILABLE = 'Käyttöehtoasiakirjoja ei voida juuri nyt näyttää. Rekisteröintiä ei voi jatkaa.';
const SERVICE_UNAVAILABLE = 'Rekisteröinnin tulosta ei voitu vahvistaa. Yritä myöhemmin uudelleen.';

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

function isExpired(expiresAt: string): boolean {
  const timestamp = Date.parse(expiresAt);
  if (!Number.isFinite(timestamp)) {
    return true;
  }
  return timestamp <= Date.now();
}

function invitationRole(role: InvitationSummary['role']): string {
  if (role === 'admin') {
    return 'ylläpitäjänä';
  }
  if (role === 'worker') {
    return 'työntekijänä';
  }
  return 'vahvistetulla roolilla';
}

function invitationDescription(summary: InvitationSummary): string {
  let description = 'Sinut on kutsuttu Sujuvastiin';
  if (summary.organization_name) {
    description = `Kutsu työtilaan ${summary.organization_name}`;
  }
  return `${description} ${invitationRole(summary.role)}.`;
}

interface LocalQrCodeProps {
  value: string;
}

function LocalQrCode({ value }: LocalQrCodeProps) {
  const [dataUrl, setDataUrl] = useState('');
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    setDataUrl('');
    setFailed(false);
    QRCode.toDataURL(value, {
      errorCorrectionLevel: 'M',
      margin: 2,
      width: 240,
    }).then((nextDataUrl) => {
      if (active) {
        setDataUrl(nextDataUrl);
      }
    }).catch(() => {
      if (active) {
        setFailed(true);
      }
    });
    return () => {
      active = false;
    };
  }, [value]);

  if (failed) {
    return <p role="alert">QR-koodia ei voitu muodostaa. Käytä manuaalista avainta.</p>;
  }
  if (!dataUrl) {
    return <p role="status">Luodaan QR-koodia…</p>;
  }
  return <img className="invitation-qr" src={dataUrl} alt="Todennussovelluksen käyttöönottokoodi" />;
}

export function InvitationPage() {
  const navigate = useNavigate();
  const handingOffToLogin = useRef(false);
  const inspectedToken = useRef('');
  const inspectionPromise = useRef<Promise<InvitationSummary> | null>(null);
  const [stage, setStage] = useState<InvitationStage>('checking');
  const [summary, setSummary] = useState<InvitationSummary | null>(null);
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [passwordAgain, setPasswordAgain] = useState('');
  const [code, setCode] = useState('');
  const [enrollment, setEnrollment] = useState<EnrollmentResponse | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [privacyReviewed, setPrivacyReviewed] = useState(false);
  const [message, setMessage] = useState('');

  useEffect(() => {
    cancelScheduledInvitationClear();
    const invitationToken = captureInvitationTokenFromLocation();
    let active = true;

    if (!invitationToken) {
      clearInvitationToken();
      setStage('error');
      setMessage(INVALID_INVITATION);
    } else {
      if (inspectionPromise.current === null) {
        inspectedToken.current = invitationToken;
        inspectionPromise.current = invitationApi.inspect(invitationToken);
      }
      inspectionPromise.current.then((result) => {
        if (!active) {
          return;
        }
        if (isExpired(result.expires_at)) {
          clearInvitationToken();
          setStage('error');
          setMessage(INVALID_INVITATION);
          return;
        }
        setSummary(result);
        if (!hasRequiredDocuments(result)) {
          setStage('error');
          setMessage(DOCUMENTS_UNAVAILABLE);
        } else if (result.flow === 'existing_account') {
          setStage('existing');
        } else {
          setStage('details');
        }
      }).catch((error: unknown) => {
        if (!active) {
          return;
        }
        clearInvitationToken();
        setStage('error');
        if (isInvitationFailure(error)) {
          setMessage(INVALID_INVITATION);
        } else {
          setMessage(GENERIC_ERROR);
        }
      });
    }

    return () => {
      active = false;
      if (!handingOffToLogin.current) {
        scheduleInvitationClear();
      }
    };
  }, []);

  async function submitDetails(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setMessage('');
    if (!displayName.trim() || password.length < 1 || password !== passwordAgain || !termsAccepted || !privacyReviewed) {
      setMessage('Tarkista nimi, salasanat ja hyväksynnät.');
      return;
    }
    const invitationToken = getInvitationToken();
    if (!invitationToken || invitationToken !== inspectedToken.current) {
      setStage('error');
      setMessage(INVALID_INVITATION);
      return;
    }
    try {
      const acknowledgements = getAcknowledgements(summary);
      if (!acknowledgements) {
        setMessage(DOCUMENTS_UNAVAILABLE);
        return;
      }
      await invitationApi.redeem(invitationToken, displayName.trim(), password, acknowledgements);
      clearInvitationToken();
      setPassword('');
      setPasswordAgain('');
      const nextEnrollment = await invitationApi.beginAuthenticator();
      setEnrollment(nextEnrollment);
      setStage('authenticator');
    } catch (error) {
      if (error instanceof Error && 'status' in error && error.status === 503) {
        setMessage(SERVICE_UNAVAILABLE);
      } else if (isInvitationFailure(error)) {
        clearInvitationToken();
        setMessage(INVALID_INVITATION);
      } else {
        setMessage(GENERIC_ERROR);
      }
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
      setEnrollment(null);
      setCode('');
      setRecoveryCodes(codes);
      setStage('recovery');
    } catch (error) {
      setMessage(isInvitationFailure(error) ? INVALID_INVITATION : GENERIC_ERROR);
    }
  }

  function cancelInvitation() {
    clearInvitationToken();
    setEnrollment(null);
    setRecoveryCodes([]);
    setPassword('');
    setPasswordAgain('');
    navigate('/kirjaudu', { replace: true });
  }

  function continueToLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const documents = getAcknowledgements(summary);
    if (!termsAccepted || !privacyReviewed || !documents) {
      setMessage('Tarkista hyväksynnät.');
      return;
    }
    if (!rememberInvitationDocuments(inspectedToken.current, documents)) {
      setMessage(INVALID_INVITATION);
      return;
    }
    handingOffToLogin.current = true;
    cancelScheduledInvitationClear();
    navigate('/kirjaudu', { replace: true });
  }

  function finishRegistration() {
    clearInvitationToken();
    setEnrollment(null);
    setRecoveryCodes([]);
    navigate('/kirjaudu', { replace: true });
  }

  const documentChoices = (
    <>
      <label className="invitation-check"><input type="checkbox" checked={termsAccepted} onChange={(event) => setTermsAccepted(event.target.checked)} required /> Hyväksyn käyttöehdot.</label>
      <label className="invitation-check"><input type="checkbox" checked={privacyReviewed} onChange={(event) => setPrivacyReviewed(event.target.checked)} required /> Olen tutustunut <a href="/tietosuoja" target="_blank" rel="noopener noreferrer">tietosuojaselosteeseen</a>.</label>
    </>
  );
  let content = <p>Valmistellaan kutsua…</p>;
  if (stage === 'details') {
    content = (
      <form className="invitation-form" onSubmit={submitDetails}>
        <p>{summary ? invitationDescription(summary) : 'Sinut on kutsuttu Sujuvastiin.'}</p>
        <label htmlFor="invitation-name">Nimi</label>
        <TextInput icon={UserRound} id="invitation-name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} autoComplete="name" required />
        <label htmlFor="invitation-password">Salasana</label>
        <PasswordInput id="invitation-password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" required />
        <label htmlFor="invitation-password-again">Salasana uudelleen</label>
        <PasswordInput id="invitation-password-again" value={passwordAgain} onChange={(event) => setPasswordAgain(event.target.value)} autoComplete="new-password" required />
        {documentChoices}
        <Button type="submit" fullWidth>Jatka</Button>
        <Button type="button" variant="utility" fullWidth onClick={cancelInvitation}>Keskeytä</Button>
      </form>
    );
  }
  if (stage === 'authenticator' && enrollment) {
    content = (
      <div className="invitation-setup">
        <p>Ota todennussovellus käyttöön. Skannaa QR-koodi tai syötä sovellukseen alla näkyvä avain.</p>
        <div className="invitation-qr-panel">
          <strong>Skannaa QR-koodi todennussovelluksella</strong>
          <LocalQrCode value={enrollment.provisioning_uri} />
        </div>
        <p className="invitation-secret"><strong>Manuaalinen avain</strong><br />{enrollment.seed_text}</p>
        <a className="button button--secondary button--full-width" href={enrollment.provisioning_uri}>Avaa käyttöönottolinkki puhelimessa</a>
        <details><summary>Näytä käyttöönottolinkki</summary><p className="invitation-uri">{enrollment.provisioning_uri}</p></details>
        <Button fullWidth onClick={() => setStage('code')}>Olen lisännyt tilin sovellukseen</Button>
        <Button variant="utility" fullWidth onClick={cancelInvitation}>Keskeytä</Button>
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
        <Button type="button" variant="utility" fullWidth onClick={cancelInvitation}>Keskeytä</Button>
      </form>
    );
  }
  if (stage === 'recovery') {
    content = (
      <div className="invitation-setup">
        <p>Tallenna palautuskoodit turvalliseen paikkaan. Ne näytetään vain tämän kerran.</p>
        <ul className="recovery-codes">{recoveryCodes.map((item) => <li key={item}>{item}</li>)}</ul>
        <Button fullWidth onClick={finishRegistration}>Siirry kirjautumiseen</Button>
      </div>
    );
  }
  if (stage === 'existing') {
    content = (
      <form className="invitation-form" onSubmit={continueToLogin}>
        <p>Tämä kutsu liitetään olemassa olevaan tiliisi.</p>
        {documentChoices}
        <Button type="submit" fullWidth>Siirry kirjautumiseen</Button>
        <Button type="button" variant="utility" fullWidth onClick={cancelInvitation}>Keskeytä</Button>
      </form>
    );
  }
  if (stage === 'error') {
    content = <div><p role="alert">{message}</p><Button fullWidth onClick={cancelInvitation}>Siirry kirjautumiseen</Button></div>;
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

function hasRequiredDocuments(summary: InvitationSummary): boolean {
  return getAcknowledgements(summary) !== null;
}

function getAcknowledgements(summary: InvitationSummary | null) {
  if (!summary || summary.accepted_documents.length !== 2) {
    return null;
  }
  let terms: string | null = null;
  let privacy: string | null = null;
  for (const document of summary.accepted_documents) {
    if (document.document_type === 'terms_accepted') {
      terms = document.document_id;
    }
    if (document.document_type === 'privacy_acknowledged') {
      privacy = document.document_id;
    }
  }
  if (!terms || !privacy || terms === privacy) {
    return null;
  }
  return { terms_accepted: terms, privacy_acknowledged: privacy };
}
