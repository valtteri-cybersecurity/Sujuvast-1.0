export function isDevPreviewEnabled(): boolean {
  if (import.meta.env.PROD === true) {
    return false;
  }

  return import.meta.env.DEV === true || import.meta.env.MODE === 'test';
}
