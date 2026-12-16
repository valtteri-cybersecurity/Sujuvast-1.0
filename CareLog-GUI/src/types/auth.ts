export interface LoginCredentials {
  identifier: string;
  password: string;
}

export interface LoginValidationErrors {
  identifier?: string;
  password?: string;
}

/**
 * The outcome of a sign-in step. 'rejected' never says which detail was wrong, as the backend
 * gives one answer to every refusal.
 */
export type AuthStepStatus = 'mfa-required' | 'authenticated' | 'rejected' | 'rate-limited' | 'unavailable';

export interface AuthServiceResult {
  status: AuthStepStatus;
  message: string;
}

/** The outcome of a sign-out. Only 'signed-out' means that the server ended the session. */
export type SignOutStatus = 'signed-out' | 'failed';

/** One organization of the signed-in person, as the server lists it. */
export interface OrganizationMembership {
  id: number;
  name: string;
  role: string;
}
