import { render as renderLibrary, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { AuthApi } from '../../src/api/authApi';
import {
  captureInvitationTokenFromLocation,
  clearInvitationToken,
  getInvitationDocuments,
  getInvitationToken,
  rememberInvitationDocuments,
} from '../../src/app/invitationSecret';
import { LoginForm } from '../../src/features/auth/LoginForm';
import type { AuthServiceResult } from '../../src/types/auth';

const unavailable: AuthServiceResult = {
  status: 'unavailable',
  message: 'Kirjautumispalvelu ei ole juuri nyt tavoitettavissa. Yritä myöhemmin uudelleen.',
};
const rejected: AuthServiceResult = {
  status: 'rejected',
  message: 'Kirjautuminen epäonnistui. Tarkista tiedot ja yritä uudelleen.',
};

function fakeApi(overrides: Partial<AuthApi> = {}): AuthApi {
  return {
    signIn: vi.fn(async () => unavailable),
    verifyMfa: vi.fn(async () => unavailable),
    hasSession: vi.fn(async () => false),
    listOrganizations: vi.fn(async () => []),
    signOut: vi.fn(async () => 'signed-out' as const),
    ...overrides,
  };
}

function render(element: ReactElement) {
  return renderInRouter(element);
}

function renderInRouter(element: ReactElement) {
  return renderLibrary(
    <MemoryRouter initialEntries={['/kirjaudu']}>
      <Routes>
        <Route path="/kirjaudu" element={element} />
        <Route path="/etusivu" element={<h1>Etusivu</h1>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('LoginForm', () => {
  it('shows Finnish required validation messages', async () => {
    const user = userEvent.setup();
    render(<LoginForm />);

    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));

    expect(screen.getByText('Syötä sähköpostiosoite tai käyttäjätunnus.')).toHaveAttribute('role', 'alert');
    expect(screen.getByText('Syötä salasana.')).toHaveAttribute('role', 'alert');
  });

  it('validates identifier length and email format', async () => {
    const user = userEvent.setup();
    render(<LoginForm />);
    const identifier = screen.getByLabelText('Sähköposti tai käyttäjätunnus');
    const password = screen.getByLabelText('Salasana');

    await user.type(identifier, 'ab');
    await user.type(password, 'synteettinen');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));
    expect(screen.getByText('Sähköpostiosoitteen tai käyttäjätunnuksen on oltava vähintään 3 merkkiä pitkä.')).toBeInTheDocument();

    await user.clear(identifier);
    await user.type(identifier, 'esa@esimerkki');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));
    expect(screen.getByText('Tarkista sähköpostiosoitteen muoto.')).toBeInTheDocument();
  });

  it('reports the unavailable service without storing credentials', async () => {
    const user = userEvent.setup();
    render(<LoginForm api={fakeApi()} />);

    await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja');
    await user.type(screen.getByLabelText('Salasana'), 'synteettinen-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));

    expect(await screen.findByText(unavailable.message)).toBeInTheDocument();
    expect(screen.getByLabelText('Salasana')).toHaveValue('');
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it('shows an accessible recovery notice and omits registration controls', async () => {
    const user = userEvent.setup();
    render(<LoginForm />);

    expect(screen.queryByRole('button', { name: 'Luo uusi tili' })).not.toBeInTheDocument();
    expect(screen.queryByText('Tai', { exact: true })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Unohditko salasanan?' }));
    expect(screen.getByRole('status')).toHaveTextContent('Salasanan palautus otetaan käyttöön tulevassa vaiheessa.');
  });

  it('asks for the one-time code after the password and signs in with it', async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      signIn: vi.fn(async () => ({ status: 'mfa-required' as const, message: '' })),
      verifyMfa: vi.fn(async () => ({ status: 'authenticated' as const, message: '' })),
    });
    render(<LoginForm api={api} />);

    await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja@example.com');
    await user.type(screen.getByLabelText('Salasana'), 'synteettinen-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));

    expect(api.signIn).toHaveBeenCalledWith({ identifier: 'testaaja@example.com', password: 'synteettinen-salasana' });
    const code = await screen.findByLabelText('Vahvistuskoodi');
    expect(screen.queryByLabelText('Salasana')).not.toBeInTheDocument();

    await user.type(code, '12345');
    await user.click(screen.getByRole('button', { name: 'Vahvista' }));
    expect(screen.getByText('Syötä kuusinumeroinen koodi.')).toBeInTheDocument();
    expect(api.verifyMfa).not.toHaveBeenCalled();

    await user.type(code, '6');
    await user.click(screen.getByRole('button', { name: 'Vahvista' }));
    expect(api.verifyMfa).toHaveBeenCalledWith('123456');
    expect(await screen.findByRole('heading', { name: 'Etusivu' })).toBeInTheDocument();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it('accepts the bound versions only after MFA and clears the invitation', async () => {
    const user = userEvent.setup();
    const documents = { terms_accepted: 'terms-v1', privacy_acknowledged: 'privacy-v2' };
    const acceptInvitation = vi.fn(async () => {});
    const api = fakeApi({
      signIn: vi.fn(async () => ({ status: 'mfa-required' as const, message: '' })),
      verifyMfa: vi.fn(async () => ({ status: 'authenticated' as const, message: '' })),
      acceptInvitation,
    });
    window.history.replaceState(null, document.title, '/kutsu#t=login-secret');
    const token = captureInvitationTokenFromLocation();
    try {
      expect(rememberInvitationDocuments(token, documents)).toBe(true);
      render(<LoginForm api={api} invitationToken={token} />);
      await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja@example.com');
      await user.type(screen.getByLabelText('Salasana'), 'synteettinen-salasana');
      await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));
      expect(acceptInvitation).not.toHaveBeenCalled();
      await user.type(await screen.findByLabelText('Vahvistuskoodi'), '123456');
      await user.click(screen.getByRole('button', { name: 'Vahvista' }));
      expect(await screen.findByRole('heading', { name: 'Etusivu' })).toBeInTheDocument();
      expect(acceptInvitation).toHaveBeenCalledExactlyOnceWith(token, documents);
      expect(getInvitationToken()).toBe('');
      expect(getInvitationDocuments(token)).toBeNull();
      expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
    } finally {
      clearInvitationToken();
      window.history.replaceState(null, document.title, '/');
    }
  });

  it('shows one message for every refusal and keeps the code step', async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      signIn: vi.fn(async () => rejected),
    });
    render(<LoginForm api={api} />);

    await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja');
    await user.type(screen.getByLabelText('Salasana'), 'väärä-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));
    expect(await screen.findByText(rejected.message)).toBeInTheDocument();
    expect(screen.getByLabelText('Salasana')).toHaveValue('');

    api.signIn = vi.fn(async () => ({ status: 'mfa-required' as const, message: '' }));
    api.verifyMfa = vi.fn(async () => rejected);
    await user.type(screen.getByLabelText('Salasana'), 'oikea-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));
    await user.type(await screen.findByLabelText('Vahvistuskoodi'), '000000');
    await user.click(screen.getByRole('button', { name: 'Vahvista' }));

    expect(await screen.findByText(rejected.message)).toBeInTheDocument();
    expect(screen.getByLabelText('Vahvistuskoodi')).toHaveValue('');

    await user.click(screen.getByRole('button', { name: 'Takaisin' }));
    expect(screen.getByLabelText('Salasana')).toBeInTheDocument();
  });

  it('offers the alias profile by default and keeps the business profile locked', () => {
    render(<LoginForm api={fakeApi()} />);

    const group = screen.getByRole('group', { name: 'Valitse käyttäjäprofiili' });
    const alias = within(group).getByRole('radio', { name: 'Alias' });
    const business = within(group).getByRole('radio', { name: /Business/ });
    expect(alias).toBeChecked();
    expect(alias).toBeEnabled();
    expect(business).not.toBeChecked();
    expect(business).toBeDisabled();
    expect(within(group).getByText('Julkaistaan 2.0-versiossa')).toBeInTheDocument();
  });

  it('never sends the profile choice to the server', async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      signIn: vi.fn(async () => ({ status: 'mfa-required' as const, message: '' })),
    });
    render(<LoginForm api={api} />);

    const alias = screen.getByRole('radio', { name: 'Alias' });
    expect(alias.closest('form')).toBeNull();
    await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja@example.com');
    await user.type(screen.getByLabelText('Salasana'), 'synteettinen-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));

    expect(api.signIn).toHaveBeenCalledTimes(1);
    expect(api.signIn).toHaveBeenCalledWith({ identifier: 'testaaja@example.com', password: 'synteettinen-salasana' });
    await screen.findByLabelText('Vahvistuskoodi');
    expect(screen.queryByRole('group', { name: 'Valitse käyttäjäprofiili' })).not.toBeInTheDocument();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });
});
