import { useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowRight, ChevronRight, KeyRound, LogIn, Mail, UserRound } from 'lucide-react';
import { authApi } from '../../api/authApi';
import { Button } from '../../components/Button';
import { FormField } from '../../components/FormField';
import { PasswordInput } from '../../components/PasswordInput';
import { StatusBanner } from '../../components/StatusBanner';
import { TextInput } from '../../components/TextInput';
import type { LoginValidationErrors } from '../../types/auth';
import { validateLogin } from './validation';

export function LoginForm() {
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  const [errors, setErrors] = useState<LoginValidationErrors>({});
  const [notice, setNotice] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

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
      const result = await authApi.signIn({ identifier: identifier.trim(), password });
      setNotice(result.message);
      setPassword('');
    } catch {
      setNotice('Kirjautumispalvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.');
    } finally {
      setIsSubmitting(false);
    }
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

  return (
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
  );
}
