import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AuthApi } from '../../src/api/authApi';
import { AppRoutes } from '../../src/app/router';
import { SessionProvider } from '../../src/app/session/SessionContext';
import type { OrganizationMembership } from '../../src/types/auth';

vi.mock('../../src/app/env', () => ({
  isDevPreviewEnabled: () => false,
  isBackendMode: () => true,
}));

const first: OrganizationMembership = { id: 7, name: 'Hoiva Oy', role: 'admin' };
const second: OrganizationMembership = { id: 8, name: 'Toinen Oy', role: 'worker' };

function fakeApi(organizations: OrganizationMembership[], hasSession = true): AuthApi {
  return {
    signIn: vi.fn(),
    verifyMfa: vi.fn(),
    hasSession: vi.fn(async () => hasSession),
    listOrganizations: vi.fn(async () => organizations),
    signOut: vi.fn(async () => 'signed-out' as const),
  };
}

// Every business read answers an empty list.
function stubBackend(status = 200) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    void url;
    void init;
    if (status !== 200) {
      return new Response(null, { status });
    }
    return new Response('[]', { status: 200 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function organizationHeaders(fetchMock: ReturnType<typeof stubBackend>): string[] {
  const values: string[] = [];
  for (const call of fetchMock.mock.calls as unknown as [string, RequestInit][]) {
    const headers = (call[1]?.headers ?? {}) as Record<string, string>;
    values.push(headers['X-Organization-Id']);
  }
  return values;
}

function renderApp(api: AuthApi, path = '/palvelut') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionProvider api={api}>
        <AppRoutes />
      </SessionProvider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('pages of a signed-in session', () => {
  it('sends a person without a session to the login page', async () => {
    const fetchMock = stubBackend();
    renderApp(fakeApi([first], false));

    expect(await screen.findByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.queryByTestId('dev-preview-button')).not.toBeInTheDocument();
  });

  it('uses only the organization the server listed, never the address or the storage', async () => {
    window.localStorage.setItem('organizationId', '99');
    window.sessionStorage.setItem('organizationId', '99');
    const fetchMock = stubBackend();
    renderApp(fakeApi([first]), '/palvelut?organization=99&X-Organization-Id=99');

    expect(await screen.findByRole('heading', { name: 'Palvelut' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalled();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/services');
    for (const header of organizationHeaders(fetchMock)) {
      expect(header).toBe('7');
    }
  });

  it('asks which organization to use when there are several', async () => {
    const user = userEvent.setup();
    const fetchMock = stubBackend();
    renderApp(fakeApi([first, second]));

    const list = await screen.findByRole('list', { name: 'Valitse organisaatio' });
    expect(fetchMock).not.toHaveBeenCalled();
    await user.click(within(list).getByRole('button', { name: 'Toinen Oy' }));

    expect(await screen.findByRole('heading', { name: 'Palvelut' })).toBeInTheDocument();
    for (const header of organizationHeaders(fetchMock)) {
      expect(header).toBe('8');
    }
  });

  it('says so when the person has no organization, and lets them sign out (I-B5)', async () => {
    const user = userEvent.setup();
    stubBackend();
    const api = fakeApi([]);
    api.signOut = vi.fn().mockResolvedValueOnce('failed').mockResolvedValue('signed-out');
    renderApp(api);
    expect(await screen.findByText('Tunnuksellasi ei ole käytössä olevaa organisaatiota.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Kirjaudu ulos' }));
    expect(await screen.findByText('Uloskirjautuminen ei onnistunut. Yritä uudelleen.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Kirjaudu ulos' }));
    expect(await screen.findByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(api.signOut).toHaveBeenCalledTimes(2);
  });

  it('lets the person sign out when the session cannot be read or no organization is chosen (I-B5)', async () => {
    const user = userEvent.setup();
    stubBackend();
    const api = fakeApi([first, second]);
    renderApp(api);
    await screen.findByRole('list', { name: 'Valitse organisaatio' });
    expect(screen.getByRole('button', { name: 'Kirjaudu ulos' })).toBeInTheDocument();

    const failing = fakeApi([first]);
    failing.hasSession = vi.fn().mockRejectedValue(new Error('503'));
    renderApp(failing);
    await screen.findByRole('button', { name: 'Yritä uudelleen' });
    await user.click(screen.getAllByRole('button', { name: 'Kirjaudu ulos' })[1]);
    expect(failing.signOut).toHaveBeenCalledTimes(1);
  });

  it('offers a retry when the session cannot be read', async () => {
    const user = userEvent.setup();
    stubBackend();
    const api = fakeApi([first]);
    api.hasSession = vi.fn().mockRejectedValueOnce(new Error('503')).mockResolvedValue(true);
    renderApp(api);

    await user.click(await screen.findByRole('button', { name: 'Yritä uudelleen' }));
    expect(await screen.findByRole('heading', { name: 'Palvelut' })).toBeInTheDocument();
  });

  it('returns to the login page and drops the organization when a request answers 401', async () => {
    stubBackend(401);
    const api = fakeApi([first]);
    renderApp(api);

    expect(await screen.findByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(api.listOrganizations).toHaveBeenCalledTimes(1);
  });

  it('signs out on the server before leaving, and stays when it failed', async () => {
    const user = userEvent.setup();
    stubBackend();
    const api = fakeApi([first]);
    api.signOut = vi.fn().mockResolvedValueOnce('failed').mockResolvedValue('signed-out');
    renderApp(api);
    await screen.findByRole('heading', { name: 'Palvelut' });

    const signOutButton = screen.getAllByRole('button', { name: 'Kirjaudu ulos' })[0];
    await user.click(signOutButton);
    expect(await screen.findByText('Uloskirjautuminen ei onnistunut. Yritä uudelleen.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Palvelut' })).toBeInTheDocument();

    await user.click(screen.getAllByRole('button', { name: 'Kirjaudu ulos' })[0]);
    expect(await screen.findByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(api.signOut).toHaveBeenCalledTimes(2);
  });
});
