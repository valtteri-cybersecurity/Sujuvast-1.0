import { describe, expect, it } from 'vitest';
import { apiTarget, devServerProxy, previewProxy } from '../../apiProxy';

describe('API proxy of the Vite servers', () => {
  it('uses the loopback backend by default', () => {
    expect(apiTarget({})).toBe('http://127.0.0.1:8000');
    expect(apiTarget({ CARELOG_API_TARGET: '' })).toBe('http://127.0.0.1:8000');
  });

  it('accepts only a loopback address with a port', () => {
    expect(apiTarget({ CARELOG_API_TARGET: 'http://127.0.0.1:8100' })).toBe('http://127.0.0.1:8100');
    expect(apiTarget({ CARELOG_API_TARGET: 'http://localhost:9000/' })).toBe('http://localhost:9000');
  });

  it('stops the configuration for any other target (L-B1)', () => {
    const refused = [
      'http://example.com:8000',
      'https://127.0.0.1:8000',
      'http://127.0.0.1',
      'http://127.0.0.1:80',
      'http://127.0.0.1:0',
      'http://127.0.0.1.example.com:8000',
      'http://user:secret@127.0.0.1:8000',
      'http://127.0.0.1:8000/other',
      'http://127.0.0.1:8000/?next=x',
      'http://10.0.0.5:8000',
      'http://[::1]:8000',
      '127.0.0.1:8000',
      'not a url',
    ];
    for (const value of refused) {
      expect(() => apiTarget({ CARELOG_API_TARGET: value })).toThrow('CARELOG_API_TARGET');
      expect(() => devServerProxy({ CARELOG_API_TARGET: value })).toThrow();
    }
  });

  it('removes the /api prefix on the way', () => {
    const proxy = devServerProxy({});
    expect(proxy['/api'].target).toBe('http://127.0.0.1:8000');
    expect(proxy['/api'].rewrite('/api/v1/auth/session')).toBe('/v1/auth/session');
  });

  it('gives the preview a proxy only for the integration run (L-B2)', () => {
    expect(previewProxy({})).toBeUndefined();
    expect(previewProxy({ CARELOG_INTEGRATION_PROXY: 'true' })).toBeUndefined();
    expect(previewProxy({ CARELOG_INTEGRATION_PROXY: '1' })?.['/api'].target).toBe('http://127.0.0.1:8000');
    expect(() => previewProxy({ CARELOG_INTEGRATION_PROXY: '1', CARELOG_API_TARGET: 'http://evil.example:80' })).toThrow();
  });
});
