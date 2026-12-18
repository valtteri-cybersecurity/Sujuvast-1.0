// The CSRF token of state-changing requests. The backend sets it in a readable cookie and
// checks that the X-CSRF-Token header equals it.
import { apiClient } from './client';

const CSRF_COOKIE_NAME = '__Host-carelog_csrf';

export function readCookie(name: string): string {
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim();
    if (cookie.startsWith(`${name}=`)) {
      return cookie.slice(name.length + 1);
    }
  }
  return '';
}

/** The CSRF token; asks the backend for one when the cookie is missing. Empty when none came. */
export async function ensureCsrfToken(): Promise<string> {
  if (!readCookie(CSRF_COOKIE_NAME)) {
    await apiClient<void>('/v1/auth/csrf');
  }
  return readCookie(CSRF_COOKIE_NAME);
}
