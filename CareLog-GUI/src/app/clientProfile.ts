/**
 * Sujuvast 1.0 uses only the alias profile. True only in a development preview that asks for
 * the business (Nimimalli) client views with VITE_BUSINESS_PREVIEW=true. A production build can
 * never enable them.
 */
export function isBusinessPreviewEnabled(): boolean {
  if (import.meta.env.PROD === true) {
    return false;
  }

  return import.meta.env.VITE_BUSINESS_PREVIEW === 'true';
}
