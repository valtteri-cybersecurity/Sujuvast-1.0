import { useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowRight, ChevronRight, KeyRound, LogIn, Mail, UserRound } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { authApi as defaultAuthApi, isMfaCode } from '../../api/authApi';
import type { AuthApi } from '../../api/authApi';
import { clearInvitationToken, getInvitationDocuments } from '../../app/invitationSecret';
import { useSession } from '../../app/session/sessionState';
import { Button } from '../../components/Button';
import { FormField } from '../../components/FormField';
import { PasswordInput } from '../../components/PasswordInput';
import { StatusBanner } from '../../components/StatusBanner';
import { TextInput } from '../../components/TextInput';
import type { LoginValidationErrors } from '../../types/auth';
import { LoginProfileSelect } from './LoginProfileSelect';
import { validateLogin } from './validation';

const UNAVAILABLE = 'Kirjautumispalvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.';
const CODE_FORMAT = 'Syötä kuusinumeroinen koodi.';

interface LoginFormProps {
  api?: AuthApi;
  invitationToken?: string;
}

export function LoginForm({ api = defaultAuthApi, invitationToken = '' }: LoginFormProps) {
  const navigate = useNavigate();
  const session = useSession();
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  const [errors, setErrors] = useState<LoginValidationErrors>({});
  const [notice, setNotice] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  // The second step: the password was accepted and the server asks for the one-time code.
  const [step, setStep] = useState<'password' | 'code'>('password');
  const [code, setCode] = useState('');
  const [codeError, setCodeError] = useState('');

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice('');
    const validationErrors = validateLogin(identifier, password);
    setErrors(validationErrors);
    if (Object.keys(validationErrors).length > 0) {
      return;
    }

    setIsSubmitting(true);
    try {
      const result = await api.signIn({ identifier: identifier.trim(), password });
      setPassword('');
      if (result.status === 'mfa-required') {
        setStep('code');
        setCode('');
        setCodeError('');
        return;
      }
      setNotice(result.message);
    } catch {
      setPassword('');
      setNotice(UNAVAILABLE);
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleCodeSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice('');
    const trimmed = code.trim();
    if (!isMfaCode(trimmed)) {
      setCodeError(CODE_FORMAT);
      return;
    }
    setCodeError('');

    setIsSubmitting(true);
    try {
      const result = await api.verifyMfa(trimmed);
      setCode('');
      if (result.status !== 'authenticated') {
        setNotice(result.message);
        return;
      }
      if (invitationToken) {
        const documents = getInvitationDocuments(invitationToken);
        if (!api.acceptInvitation || !documents) {
          clearInvitationToken();
          setNotice(UNAVAILABLE);
          return;
        }
        try {
          await api.acceptInvitation(invitationToken, documents);
        } catch {
          clearInvitationToken();
          setNotice(UNAVAILABLE);
          return;
        }
        clearInvitationToken();
      }
      // The pages read the session and its organizations from the server.
      if (session) {
        await session.refresh();
      }
      navigate('/etusivu', { replace: true });
    } catch {
      setCode('');
      setNotice(UNAVAILABLE);
    } finally {
      setIsSubmitting(false);
    }
  }

  function restart() {
    clearInvitationToken();
    setStep('password');
    setCode('');
    setCodeError('');
    setNotice('');
  }

  let identifierErrorId;
  if (errors.identifier) {
    identifierErrorId = 'login-identifier-error';
  }
  let passwordErrorId;
  if (errors.password) {
    passwordErrorId = 'login-password-error';
  }
  let submitLabel = 'Kirjaudu sisään';
  if (isSubmitting) {
    submitLabel = 'Tarkistetaan…';
  }
  let statusMessage = null;
  if (notice) {
    statusMessage = <StatusBanner message={notice} onDismiss={() => setNotice('')} />;
  }

  if (step === 'code') {
    let codeErrorId;
    if (codeError) {
      codeErrorId = 'login-code-error';
    }
    let codeLabel = 'Vahvista';
    if (isSubmitting) {
      codeLabel = 'Tarkistetaan…';
    }
    return (
      <form className="login-form" onSubmit={handleCodeSubmit} noValidate>
        <FormField id="login-code" label="Vahvistuskoodi" error={codeError}>
          <TextInput
            id="login-code"
            name="code"
            icon={KeyRound}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            placeholder="123456"
            autoComplete="one-time-code"
            inputMode="numeric"
            maxLength={6}
            invalid={Boolean(codeError)}
            describedBy={codeErrorId}
          />
        </FormField>

        <Button
          type="submit"
          icon={LogIn}
          trailingIcon={ArrowRight}
          fullWidth
          disabled={isSubmitting}
          className="login-form__submit"
        >
          {codeLabel}
        </Button>
        <Button type="button" variant="utility" fullWidth disabled={isSubmitting} onClick={restart}>
          Takaisin
        </Button>

        {statusMessage}
      </form>
    );
  }

  // The profile choice stays outside the form, so that it is never submitted.
  return (
    <>
      <LoginProfileSelect />
      <form className="login-form" onSubmit={handleSubmit} noValidate>
        <FormField id="login-identifier" label="Sähköposti tai käyttäjätunnus" error={errors.identifier}>
          <TextInput
            id="login-identifier"
            name="identifier"
            icon={Mail}
            mobileIcon={UserRound}
            value={identifier}
            onChange={(event) => setIdentifier(event.target.value)}
            placeholder="Sähköposti tai käyttäjätunnus"
            autoComplete="username"
            invalid={Boolean(errors.identifier)}
            describedBy={identifierErrorId}
          />
        </FormField>

        <FormField id="login-password" label="Salasana" error={errors.password}>
          <PasswordInput
            id="login-password"
            name="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="Salasana"
            invalid={Boolean(errors.password)}
            describedBy={passwordErrorId}
          />
        </FormField>

        <div className="login-form__options">
          <label className="login-form__remember">
            <input
              type="checkbox"
              checked={remember}
              onChange={(event) => setRemember(event.target.checked)}
            />
            <span className="login-form__remember-desktop">Muista minut</span>
            <span className="login-form__remember-mobile">Pidä minut kirjautuneena</span>
          </label>
          <button
            type="button"
            className="login-form__recovery"
            onClick={() => setNotice('Salasanan palautus otetaan käyttöön tulevassa vaiheessa.')}
          >
            <KeyRound aria-hidden="true" />
            <span className="login-form__recovery-divider" aria-hidden="true" />
            <span>Unohditko salasanan?</span>
            <ChevronRight aria-hidden="true" />
          </button>
        </div>

        <Button
          type="submit"
          icon={LogIn}
          trailingIcon={ArrowRight}
          fullWidth
          disabled={isSubmitting}
          className="login-form__submit"
        >
          {submitLabel}
        </Button>

        {statusMessage}
      </form>
    </>
  );
}
