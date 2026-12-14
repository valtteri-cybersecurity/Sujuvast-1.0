// The /api proxy of the Vite servers (APP-INT-01B, L-B1 and L-B2). The proxy forwards the session
// and CSRF cookies and the sign-in bodies, so it may only reach a backend on this machine: any
// other target stops the configuration from loading.

// The backend serves its routes under /api/v1 (carelog/api/v1/router.py), so the path is
// forwarded unchanged.
export const API_PREFIX = '/api';
const DEFAULT_TARGET = 'http://127.0.0.1:8000';
const LOOPBACK_HOSTS = ['127.0.0.1', 'localhost'];
const TARGET_ERROR = 'CARELOG_API_TARGET must be http://127.0.0.1:<port> or http://localhost:<port>';

type Environment = Record<string, string | undefined>;

export interface ApiProxy {
  [prefix: string]: { target: string };
}

/** The validated loopback address of the backend, without a path. Throws for anything else. */
export function apiTarget(environment: Environment): string {
  const value = environment.CARELOG_API_TARGET;
  if (value === undefined || value === '') {
    return DEFAULT_TARGET;
  }
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error(TARGET_ERROR);
  }
  let portIsDigits = url.port.length > 0;
  for (const character of url.port) {
    if (character < '0' || character > '9') {
      portIsDigits = false;
    }
  }
  const port = Number(url.port);
  const valid =
    url.protocol === 'http:' &&
    LOOPBACK_HOSTS.includes(url.hostname) &&
    portIsDigits &&
    port >= 1 &&
    port <= 65535 &&
    url.username === '' &&
    url.password === '' &&
    url.pathname === '/' &&
    url.search === '' &&
    url.hash === '';
  if (!valid) {
    throw new Error(TARGET_ERROR);
  }
  return `http://${url.hostname}:${port}`;
}

function proxyTo(target: string): ApiProxy {
  return {
    [API_PREFIX]: {
      target,
    },
  };
}

/** The proxy of the development server, always to a loopback backend. */
export function devServerProxy(environment: Environment): ApiProxy {
  return proxyTo(apiTarget(environment));
}

/**
 * The proxy of vite preview, only for the integration run that asks for it with
 * CARELOG_INTEGRATION_PROXY=1. Without the flag the preview has no proxy.
 */
export function previewProxy(environment: Environment): ApiProxy | undefined {
  if (environment.CARELOG_INTEGRATION_PROXY !== '1') {
    return undefined;
  }
  return proxyTo(apiTarget(environment));
}
