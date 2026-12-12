export function isDevPreviewEnabled(): boolean {
  if (import.meta.env.PROD === true) {
    return false;
  }

  return import.meta.env.DEV === true || import.meta.env.MODE === 'test';
}

/**
 * True only in the static demo build (`npm run build:demo`, Vite mode "demo"). The demo uses the
 * synthetic preview gateways and has no backend. Every other build returns false.
 */
export function isDemoBuild(): boolean {
  return import.meta.env.PROD === true && import.meta.env.MODE === 'demo';
}
