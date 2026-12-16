const API_BASE_PATH = '/api';
// A request that gets no answer in this time is given up, so no view waits forever.
export const DEFAULT_TIMEOUT_MS = 15000;
// A file export may take longer than a read.
export const DOWNLOAD_TIMEOUT_MS = 60000;
// The authentication endpoints answer a 401 of their own; it never means a lost session.
const AUTH_PATH_PREFIX = '/v1/auth/';

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super('Palvelupyyntö epäonnistui. Yritä myöhemmin uudelleen.');
    this.name = 'ApiError';
    this.status = status;
  }
}

/** The request got no answer in time. Like a lost connection, a write may still have saved. */
export class ApiTimeoutError extends Error {
  constructor() {
    super('Palvelu ei vastannut ajoissa. Yritä myöhemmin uudelleen.');
    this.name = 'ApiTimeoutError';
  }
}

export interface ApiRequestOptions extends RequestInit {
  timeoutMs?: number;
}

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

/** Calls the listener when a business request answers 401, that is when the session has ended. */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

function notifyUnauthorized(path: string) {
  if (path.startsWith(AUTH_PATH_PREFIX)) {
    return;
  }
  for (const listener of unauthorizedListeners) {
    listener();
  }
}

const PATH_ERROR = 'API-polun on alettava kauttaviivalla.';

/**
 * The path must stay under /api: it starts with one slash, and its path part has no dot segment,
 * no backslash and no percent-encoded dot or backslash (L-B3). The query is not checked here.
 */
function checkPath(path: string) {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error(PATH_ERROR);
  }
  let pathPart = path;
  const queryStart = path.indexOf('?');
  if (queryStart >= 0) {
    pathPart = path.slice(0, queryStart);
  }
  const lowered = pathPart.toLowerCase();
  if (lowered.includes('\\') || lowered.includes('%5c') || lowered.includes('%2e')) {
    throw new Error(PATH_ERROR);
  }
  for (const segment of pathPart.split('/')) {
    if (segment === '.' || segment === '..') {
      throw new Error(PATH_ERROR);
    }
  }
}

/** Sends the request with a time limit. A signal of the caller still cancels it. */
async function fetchWithTimeout<T>(
  path: string,
  init: ApiRequestOptions,
  defaultTimeoutMs: number,
  consume: (response: Response) => Promise<T>,
): Promise<T> {
  const { timeoutMs, signal: callerSignal, ...requestInit } = init;
  let limit = defaultTimeoutMs;
  if (timeoutMs !== undefined) {
    limit = timeoutMs;
  }
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, limit);
  function forwardAbort() {
    controller.abort();
  }
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort();
    } else {
      callerSignal.addEventListener('abort', forwardAbort);
    }
  }

  try {
    const response = await fetch(`${API_BASE_PATH}${path}`, {
      ...requestInit,
      credentials: 'same-origin',
      signal: controller.signal,
    });
    if (response.status === 401) {
      notifyUnauthorized(path);
    }
    return await consume(response);
  } catch (error) {
    if (timedOut) {
      throw new ApiTimeoutError();
    }
    throw error;
  } finally {
    clearTimeout(timer);
    if (callerSignal) {
      callerSignal.removeEventListener('abort', forwardAbort);
    }
  }
}

/** An error body is never read. Cancelling it ends the request instead of leaving it open. */
async function discardBody(response: Response): Promise<void> {
  try {
    await response.body?.cancel();
  } catch {
    // The status of the answer is what the caller gets.
  }
}

export async function apiClient<T>(path: string, init: ApiRequestOptions = {}): Promise<T> {
  checkPath(path);

  return fetchWithTimeout<T>(
    path,
    {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...init.headers,
      },
    },
    DEFAULT_TIMEOUT_MS,
    async (response) => {
      if (!response.ok) {
        await discardBody(response);
        throw new ApiError(response.status);
      }
      if (response.status === 204) {
        return undefined as T;
      }
      return response.json() as Promise<T>;
    },
  );
}

/** Downloads a file. The response body is returned as it is, never parsed. */
export async function apiDownload(path: string, init: ApiRequestOptions = {}): Promise<Blob> {
  checkPath(path);

  return fetchWithTimeout<Blob>(path, init, DOWNLOAD_TIMEOUT_MS, async (response) => {
    if (!response.ok) {
      await discardBody(response);
      throw new ApiError(response.status);
    }
    return response.blob();
  });
}
