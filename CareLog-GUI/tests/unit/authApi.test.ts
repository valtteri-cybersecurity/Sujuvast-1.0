import { afterEach, describe, expect, it, vi } from 'vitest';
import { authApi } from '../../src/api/authApi';

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubCookie(value: string) {
  vi.spyOn(document, 'cookie', 'get').mockReturnValue(value);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('authentication API', () => {
  it('sends the password step with the CSRF token and asks for the code', async () => {
    const cookie = vi.spyOn(document, 'cookie', 'get').mockReturnValue('');
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      void init;
      if (url === '/api/v1/auth/csrf') {
        cookie.mockReturnValue('__Host-carelog_csrf=fresh');
        return new Response(null, { status: 204 });
      }
      return jsonResponse({ status: 'mfa_required' });
    });
    vi.stubGlobal('fetch', fetchMock);

    const result = await authApi.signIn({ identifier: 'testaaja@example.com', password: 'synteettinen' });

    expect(result.status).toBe('mfa-required');
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(['/api/v1/auth/csrf', '/api/v1/auth/login']);
    const init = fetchMock.mock.calls[1][1] as RequestInit;
    expect(init.method).toBe('POST');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers).toMatchObject({ 'X-CSRF-Token': 'fresh' });
    expect(init.headers).not.toHaveProperty('X-Organization-Id');
    expect(JSON.parse(String(init.body))).toEqual({ email: 'testaaja@example.com', password: 'synteettinen' });
  });

  it('maps the refusals without telling which detail was wrong', async () => {
    stubCookie('__Host-carelog_csrf=token');
    const cases: [number, string][] = [
      [401, 'rejected'],
      [422, 'rejected'],
      [429, 'rate-limited'],
      [403, 'unavailable'],
      [503, 'unavailable'],
    ];
    const messages = new Set<string>();
    for (const [status, expected] of cases) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'Authentication failed' }, status)));
      const login = await authApi.signIn({ identifier: 'a@b.fi', password: 'x' });
      const mfa = await authApi.verifyMfa('123456');
      expect(login.status).toBe(expected);
      expect(mfa.status).toBe(expected);
      if (expected === 'rejected') {
        messages.add(login.message);
        messages.add(mfa.message);
      }
    }
    expect(messages.size).toBe(1);
  });

  it('treats an unexpected success body and a lost connection as unavailable', async () => {
    stubCookie('__Host-carelog_csrf=token');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ status: 'authenticated' })));
    expect((await authApi.signIn({ identifier: 'a@b.fi', password: 'x' })).status).toBe('unavailable');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    expect((await authApi.verifyMfa('123456')).status).toBe('unavailable');
  });

  it('sends no request for a code that is not six digits', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    for (const code of ['12345', '1234567', '12345a', '١٢٣٤٥٦', '']) {
      expect((await authApi.verifyMfa(code)).status).toBe('rejected');
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('completes the code step with the CSRF token', async () => {
    stubCookie('__Host-carelog_csrf=token');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: 'authenticated' }));
    vi.stubGlobal('fetch', fetchMock);

    expect((await authApi.verifyMfa('012345')).status).toBe('authenticated');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/auth/mfa');
    expect(init.headers).toMatchObject({ 'X-CSRF-Token': 'token' });
    expect(JSON.parse(init.body)).toEqual({ code: '012345' });
  });

  it('reads the session: 401 is no session, other failures are unknown', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ authenticated: true, assurance_level: 'aal2', expires_at: 'x' })));
    await expect(authApi.hasSession()).resolves.toBe(true);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'Authentication required' }, 401)));
    await expect(authApi.hasSession()).resolves.toBe(false);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'Service unavailable' }, 503)));
    await expect(authApi.hasSession()).rejects.toThrow();
  });

  it('keeps only valid organization rows and their three fields', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse([{ id: 4, name: 'Hoiva Oy', industry: 'care', role: 'admin', extra: 'x' }])),
    );
    await expect(authApi.listOrganizations()).resolves.toEqual([{ id: 4, name: 'Hoiva Oy', role: 'admin' }]);

    for (const body of [{}, [{ id: 0, name: 'A', role: 'admin' }], [{ id: 1, name: 2, role: 'admin' }], [null]]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(authApi.listOrganizations()).rejects.toThrow();
    }
  });

  it('claims a sign-out only when the server confirmed it', async () => {
    stubCookie('__Host-carelog_csrf=token');
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(authApi.signOut()).resolves.toBe('signed-out');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/auth/logout');
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'X-CSRF-Token': 'token' });

    for (const status of [403, 503]) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'Outcome unknown' }, status)));
      await expect(authApi.signOut()).resolves.toBe('failed');
    }
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')));
    await expect(authApi.signOut()).resolves.toBe('failed');
  });
});
