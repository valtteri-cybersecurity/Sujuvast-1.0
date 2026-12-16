// Sign-in, the session check, the organizations of the session and sign-out. Tokens travel
// only in HttpOnly cookies; nothing of them is read or kept here.
import type { AuthServiceResult, LoginCredentials, OrganizationMembership, SignOutStatus } from '../types/auth';
import { ApiError, apiClient } from './client';
import { ensureCsrfToken } from './csrf';
import { isValidId } from './organizationRequests';
import { invitationApi, type InvitationAcknowledgements } from './invitationApi';

const MFA_CODE_LENGTH = 6;

const messages = {
  mfaRequired: 'Syötä todennussovelluksen kuusinumeroinen koodi.',
  authenticated: 'Kirjautuminen onnistui.',
  // The same text for every refusal: it never tells which detail was wrong.
  rejected: 'Kirjautuminen epäonnistui. Tarkista tiedot ja yritä uudelleen.',
  rateLimited: 'Liian monta yritystä. Odota hetki ja yritä uudelleen.',
  unavailable: 'Kirjautumispalvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.',
};

function failure(error: unknown): AuthServiceResult {
  if (error instanceof ApiError) {
    // 401 is the one answer of a refusal; 422 means an input the server does not accept.
    if (error.status === 401 || error.status === 422) {
      return { status: 'rejected', message: messages.rejected };
    }
    if (error.status === 429) {
      return { status: 'rate-limited', message: messages.rateLimited };
    }
  }
  return { status: 'unavailable', message: messages.unavailable };
}

/** Sends a state-changing authentication request with the CSRF token. */
async function postWithCsrf<T>(path: string, body: unknown): Promise<T> {
  const token = await ensureCsrfToken();
  if (!token) {
    throw new Error('CSRF token missing');
  }
  return apiClient<T>(path, {
    method: 'POST',
    headers: { 'X-CSRF-Token': token },
    body: JSON.stringify(body),
  });
}

function statusOf(value: unknown): unknown {
  if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
    return (value as Record<string, unknown>).status;
  }
  return undefined;
}

export function isMfaCode(code: string): boolean {
  if (code.length !== MFA_CODE_LENGTH) {
    return false;
  }
  for (const character of code) {
    if (character < '0' || character > '9') {
      return false;
    }
  }
  return true;
}

export interface AuthApi {
  /** The password step. Success never signs in by itself: the second factor follows. */
  signIn(credentials: LoginCredentials): Promise<AuthServiceResult>;
  /** The second factor. Success sets the session cookie. */
  verifyMfa(code: string): Promise<AuthServiceResult>;
  acceptInvitation?(token: string, acknowledgements: InvitationAcknowledgements): Promise<void>;
  /** True when the session cookie names a valid session, false when it does not. Throws when unknown. */
  hasSession(): Promise<boolean>;
  /** The organizations the signed-in person may select. Throws when they cannot be read. */
  listOrganizations(): Promise<OrganizationMembership[]>;
  signOut(): Promise<SignOutStatus>;
}

export const authApi: AuthApi = {
  async signIn(credentials) {
    try {
      const response = await postWithCsrf<unknown>('/v1/auth/login', {
        email: credentials.identifier,
        password: credentials.password,
      });
      if (statusOf(response) !== 'mfa_required') {
        return { status: 'unavailable', message: messages.unavailable };
      }
      return { status: 'mfa-required', message: messages.mfaRequired };
    } catch (error) {
      return failure(error);
    }
  },

  async verifyMfa(code) {
    if (!isMfaCode(code)) {
      return { status: 'rejected', message: messages.rejected };
    }
    try {
      const response = await postWithCsrf<unknown>('/v1/auth/mfa', { code });
      if (statusOf(response) !== 'authenticated') {
        return { status: 'unavailable', message: messages.unavailable };
      }
      return { status: 'authenticated', message: messages.authenticated };
    } catch (error) {
      return failure(error);
    }
  },

  async acceptInvitation(token, acknowledgements) {
    await invitationApi.accept(token, acknowledgements);
  },

  async hasSession() {
    try {
      const response = await apiClient<unknown>('/v1/auth/session');
      if (typeof response === 'object' && response !== null) {
        return (response as Record<string, unknown>).authenticated === true;
      }
      return false;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        return false;
      }
      throw error;
    }
  },

  async listOrganizations() {
    const response = await apiClient<unknown>('/v1/auth/organizations');
    if (!Array.isArray(response)) {
      throw new Error('Invalid organization list');
    }
    // Only the fields the view needs are kept, and a broken row fails the whole list.
    const organizations: OrganizationMembership[] = [];
    for (const item of response) {
      if (typeof item !== 'object' || item === null) {
        throw new Error('Invalid organization row');
      }
      const row = item as Record<string, unknown>;
      if (!isValidId(row.id) || typeof row.name !== 'string' || typeof row.role !== 'string') {
        throw new Error('Invalid organization row');
      }
      organizations.push({ id: row.id, name: row.name, role: row.role });
    }
    return organizations;
  },

  async signOut() {
    try {
      await postWithCsrf<void>('/v1/auth/logout', {});
      return 'signed-out';
    } catch {
      // The server keeps the cookie unless it confirmed the revocation, so a sign-out that
      // failed or has an unknown result can be repeated. Success is never claimed here.
      return 'failed';
    }
  },
};
