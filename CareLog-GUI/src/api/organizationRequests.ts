// Requests of the HTTP gateways within one organization: the organization header, the CSRF
// token of state-changing requests and the error kinds the views show.
import { VisitGatewayError } from '../features/visits/visitGateway';
import type { VisitErrorKind } from '../features/visits/visitGateway';
import { ApiError, apiClient, apiDownload } from './client';

const CSRF_COOKIE_NAME = '__Host-carelog_csrf';
// The largest id the backend accepts in a path.
const MAXIMUM_ID = 2147483647;

function readCookie(name: string): string {
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim();
    if (cookie.startsWith(`${name}=`)) {
      return cookie.slice(name.length + 1);
    }
  }
  return '';
}

export function errorKind(error: unknown, isWrite: boolean): VisitErrorKind {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return 'unauthorized';
    }
    if (error.status === 403) {
      return 'forbidden';
    }
    if (error.status === 404) {
      return 'not-found';
    }
    if (error.status === 422) {
      return 'invalid';
    }
    if (error.status === 429) {
      return 'rate-limited';
    }
  }
  // A lost connection or a server error can follow a commit that succeeded.
  if (isWrite) {
    return 'unknown-outcome';
  }
  return 'unavailable';
}

export function isValidId(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= MAXIMUM_ID;
}

export function textOrNull(value: unknown): string | null {
  if (typeof value === 'string') {
    return value;
  }
  return null;
}

/** Checks that a value is an object of a response row; anything else means a broken response. */
export function asRow(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    throw new VisitGatewayError('unavailable');
  }
  return value as Record<string, unknown>;
}

/** Checks that a value is a list of response rows. */
export function asRows(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) {
    throw new VisitGatewayError('unavailable');
  }
  const rows: Record<string, unknown>[] = [];
  for (const item of value) {
    rows.push(asRow(item));
  }
  return rows;
}

export interface OrganizationRequests {
  readonly headers: Record<string, string>;
  /** Reads a resource. A failure is never a save, so it is unavailable unless refused. */
  read<T>(path: string): Promise<T>;
  /** Sends a state-changing request with the CSRF token. */
  write<T>(path: string, method: string, body: unknown, extraHeaders?: Record<string, string>): Promise<T>;
  /** Sends a file as the raw body of a state-changing request, with the CSRF token. */
  upload(path: string, body: Blob, contentType: string): Promise<void>;
  /** Downloads a file. A failure is never a save, so it is unavailable unless refused. */
  download(path: string): Promise<Blob>;
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createOrganizationRequests(organizationId: number): OrganizationRequests {
  if (!Number.isInteger(organizationId) || organizationId < 1) {
    throw new Error('Virheellinen organisaatio.');
  }
  const headers = { 'X-Organization-Id': String(organizationId) };

  async function writeWithToken<T>(path: string, init: RequestInit, extraHeaders: Record<string, string>): Promise<T> {
    let token = '';
    try {
      token = await ensureCsrfToken();
    } catch (error) {
      // Nothing was sent yet, so this failure cannot have saved anything.
      throw new VisitGatewayError(errorKind(error, false));
    }
    if (!token) {
      throw new VisitGatewayError('unavailable');
    }

    try {
      return await apiClient<T>(path, {
        ...init,
        headers: { ...headers, ...extraHeaders, 'X-CSRF-Token': token },
      });
    } catch (error) {
      throw new VisitGatewayError(errorKind(error, true));
    }
  }

  async function ensureCsrfToken(): Promise<string> {
    if (!readCookie(CSRF_COOKIE_NAME)) {
      await apiClient<void>('/v1/auth/csrf');
    }
    return readCookie(CSRF_COOKIE_NAME);
  }

  return {
    headers,

    async read<T>(path: string): Promise<T> {
      try {
        return await apiClient<T>(path, { headers });
      } catch (error) {
        throw new VisitGatewayError(errorKind(error, false));
      }
    },

    async write<T>(path: string, method: string, body: unknown, extraHeaders: Record<string, string> = {}): Promise<T> {
      return writeWithToken<T>(path, { method, body: JSON.stringify(body) }, extraHeaders);
    },

    async upload(path: string, body: Blob, contentType: string): Promise<void> {
      await writeWithToken<unknown>(path, { method: 'PUT', body }, { 'Content-Type': contentType });
    },

    async download(path: string): Promise<Blob> {
      try {
        return await apiDownload(path, { headers });
      } catch (error) {
        throw new VisitGatewayError(errorKind(error, false));
      }
    },
  };
}
