export function isDevPreviewEnabled(): boolean {
  if (import.meta.env.PROD === true) {
    return false;
  }

  return import.meta.env.DEV === true || import.meta.env.MODE === 'test';
}

/**
 * True when the pages use the real backend behind a signed-in session: always in a production
 * build, and in development only when VITE_CARELOG_BACKEND=true asks for it. Otherwise the
 * development preview with its synthetic data is used.
 */
export function isBackendMode(): boolean {
  if (import.meta.env.PROD === true) {
    return true;
  }
  return import.meta.env.VITE_CARELOG_BACKEND === 'true';
}
