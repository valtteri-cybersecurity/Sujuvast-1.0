import { describe, expect, it, vi } from 'vitest';
import { isDevPreviewEnabled } from '../../src/app/env';

describe('isDevPreviewEnabled', () => {
  it('allows the preview in the test environment', () => {
    expect(isDevPreviewEnabled()).toBe(true);
  });

  it('strictly blocks production even when development flags are present', () => {
    vi.stubEnv('PROD', true);
    vi.stubEnv('DEV', true);
    vi.stubEnv('MODE', 'development');

    expect(isDevPreviewEnabled()).toBe(false);
  });

  it('blocks the preview outside development and test modes', () => {
    vi.stubEnv('PROD', false);
    vi.stubEnv('DEV', false);
    vi.stubEnv('MODE', 'production');

    expect(isDevPreviewEnabled()).toBe(false);
  });
});
