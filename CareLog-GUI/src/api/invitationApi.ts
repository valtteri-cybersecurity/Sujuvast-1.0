import { ApiError, apiClient } from './client';
import { ensureCsrfToken } from './csrf';

export interface InvitationSummary {
  organization_name: string | null;
  role: 'admin' | 'worker' | null;
  flow: 'new_account' | 'existing_account';
  expires_at: string;
  accepted_documents: AcceptedDocumentVersion[];
}

export interface AcceptedDocumentVersion {
  document_id: string;
  document_type: 'terms_accepted' | 'privacy_acknowledged';
  version: string;
  effective_at: string;
  content_sha256: string;
  immutable_reference: string;
}

export interface InvitationAcknowledgements {
  terms_accepted: string;
  privacy_acknowledged: string;
}

export interface EnrollmentResponse {
  authenticator_id: number;
  provisioning_uri: string;
  seed_text: string;
  expires_at: string;
}

export interface InvitationApi {
  inspect(token: string): Promise<InvitationSummary>;
  accept(token: string, acknowledgements: InvitationAcknowledgements): Promise<void>;
  redeem(token: string, displayName: string, password: string, acknowledgements: InvitationAcknowledgements): Promise<void>;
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

function isSha256(value: unknown): value is string {
  if (typeof value !== 'string' || value.length !== 64) {
    return false;
  }
  for (const character of value) {
    if (!'0123456789abcdef'.includes(character)) {
      return false;
    }
  }
  return true;
}

function readSummary(value: unknown): InvitationSummary {
  const row = readObject(value);
  const documents = row.accepted_documents;
  if (!Array.isArray(documents)) {
    throw new Error('Invalid invitation documents');
  }
  const acceptedDocuments: AcceptedDocumentVersion[] = [];
  for (const item of documents) {
    const document = readObject(item);
    if (
      (document.document_type !== 'terms_accepted' && document.document_type !== 'privacy_acknowledged') ||
      typeof document.document_id !== 'string' || document.document_id.length === 0 ||
      typeof document.version !== 'string' || document.version.length === 0 ||
      typeof document.effective_at !== 'string' || !Number.isFinite(Date.parse(document.effective_at)) ||
      !isSha256(document.content_sha256) ||
      typeof document.immutable_reference !== 'string' || document.immutable_reference.length === 0
    ) {
      throw new Error('Invalid invitation documents');
    }
    acceptedDocuments.push(document as unknown as AcceptedDocumentVersion);
  }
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
    accepted_documents: acceptedDocuments,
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

  async redeem(token, displayName, password, acknowledgements) {
    await postWithCsrf<void>('/v1/auth/invitations/redeem', {
      invitation_token: token,
      display_name: displayName,
      new_password: password,
      acknowledgements,
    });
  },

  async accept(token, acknowledgements) {
    await postWithCsrf<void>('/v1/auth/invitations/accept', {
      invitation_token: token,
      acknowledgements,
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
