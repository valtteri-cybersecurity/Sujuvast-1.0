import { ApiError, apiClient } from './client';
import { ensureCsrfToken } from './csrf';

export interface InvitationSummary {
  organization_name: string | null;
  role: 'admin' | 'worker' | null;
  flow: 'new_account' | 'existing_account';
  expires_at: string;
}

export interface EnrollmentResponse {
  authenticator_id: number;
  provisioning_uri: string;
  seed_text: string;
  expires_at: string;
}

export interface InvitationApi {
  inspect(token: string): Promise<InvitationSummary>;
  accept(token: string): Promise<void>;
  redeem(token: string, displayName: string, password: string): Promise<void>;
  beginAuthenticator(): Promise<EnrollmentResponse>;
  completeAuthenticator(authenticatorId: number, code: string): Promise<string[]>;
}

async function postWithCsrf<T>(path: string, body: unknown): Promise<T> {
  const csrf = await ensureCsrfToken();
  if (!csrf) {
    throw new Error('CSRF token missing');
  }
  return apiClient<T>(path, {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrf },
    body: JSON.stringify(body),
  });
}

function readObject(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new Error('Invalid invitation response');
  }
  return value as Record<string, unknown>;
}

function readSummary(value: unknown): InvitationSummary {
  const row = readObject(value);
  if (
    (row.organization_name !== null && typeof row.organization_name !== 'string') ||
    (row.role !== null && row.role !== 'admin' && row.role !== 'worker') ||
    (row.flow !== 'new_account' && row.flow !== 'existing_account') ||
    typeof row.expires_at !== 'string'
  ) {
    throw new Error('Invalid invitation response');
  }
  return {
    organization_name: row.organization_name as string | null,
    role: row.role as 'admin' | 'worker' | null,
    flow: row.flow as 'new_account' | 'existing_account',
    expires_at: row.expires_at,
  };
}

function readEnrollment(value: unknown): EnrollmentResponse {
  const row = readObject(value);
  if (
    typeof row.authenticator_id !== 'number' ||
    !Number.isSafeInteger(row.authenticator_id) ||
    row.authenticator_id < 1 ||
    typeof row.provisioning_uri !== 'string' ||
    !row.provisioning_uri.startsWith('otpauth://') ||
    typeof row.seed_text !== 'string' ||
    row.seed_text.length === 0 ||
    typeof row.expires_at !== 'string'
  ) {
    throw new Error('Invalid authenticator response');
  }
  return {
    authenticator_id: row.authenticator_id,
    provisioning_uri: row.provisioning_uri,
    seed_text: row.seed_text,
    expires_at: row.expires_at,
  };
}

export const invitationApi: InvitationApi = {
  async inspect(token) {
    const response = await postWithCsrf<unknown>('/v1/auth/invitations/inspect', {
      invitation_token: token,
    });
    return readSummary(response);
  },

  async redeem(token, displayName, password) {
    await postWithCsrf<void>('/v1/auth/invitations/redeem', {
      invitation_token: token,
      display_name: displayName,
      new_password: password,
    });
  },

  async accept(token) {
    await postWithCsrf<void>('/v1/auth/invitations/accept', {
      invitation_token: token,
    });
  },

  async beginAuthenticator() {
    const response = await postWithCsrf<unknown>('/v1/auth/activation/authenticator', {});
    return readEnrollment(response);
  },

  async completeAuthenticator(authenticatorId, code) {
    const response = await postWithCsrf<unknown>('/v1/auth/activation/complete', {
      authenticator_id: authenticatorId,
      code,
    });
    const row = readObject(response);
    if (!Array.isArray(row.recovery_codes) || row.recovery_codes.some((item) => typeof item !== 'string')) {
      throw new Error('Invalid recovery response');
    }
    return row.recovery_codes;
  },
};

export function isInvitationFailure(error: unknown): boolean {
  if (!(error instanceof ApiError)) {
    return false;
  }
  return error.status === 400 || error.status === 401 || error.status === 404 || error.status === 409 || error.status === 410 || error.status === 422;
}
