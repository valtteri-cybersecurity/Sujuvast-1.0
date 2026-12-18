import type { LoginValidationErrors } from '../../types/auth';

const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateIdentifier(identifier: string): string | undefined {
  const trimmedIdentifier = identifier.trim();
  if (!trimmedIdentifier) {
    return 'Syötä sähköpostiosoite tai käyttäjätunnus.';
  }
  if (trimmedIdentifier.length < 3) {
    return 'Sähköpostiosoitteen tai käyttäjätunnuksen on oltava vähintään 3 merkkiä pitkä.';
  }
  if (trimmedIdentifier.includes('@') && !emailPattern.test(trimmedIdentifier)) {
    return 'Tarkista sähköpostiosoitteen muoto.';
  }
  return undefined;
}

export function validatePassword(password: string): string | undefined {
  if (!password) {
    return 'Syötä salasana.';
  }
  return undefined;
}

export function validateLogin(identifier: string, password: string): LoginValidationErrors {
  const errors: LoginValidationErrors = {};
  const identifierError = validateIdentifier(identifier);
  const passwordError = validatePassword(password);

  if (identifierError) {
    errors.identifier = identifierError;
  }
  if (passwordError) {
    errors.password = passwordError;
  }

  return errors;
}
