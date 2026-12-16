import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { clearInvitationToken, captureInvitationTokenFromLocation, getInvitationDocuments, getInvitationToken } from '../../src/app/invitationSecret';
import { ApiError } from '../../src/api/client';
import { invitationApi } from '../../src/api/invitationApi';
import { InvitationPage } from '../../src/features/auth/InvitationPage';

vi.mock('qrcode', () => ({
  default: {
    toDataURL: vi.fn(async () => 'data:image/png;base64,local-qr'),
  },
}));

const future = '2099-01-01T00:00:00.000Z';
const acceptedDocuments = [
  {
    document_id: 'terms-v1',
    document_type: 'terms_accepted' as const,
    version: '1.0',
    effective_at: '2026-01-01T00:00:00.000Z',
    content_sha256: 'a'.repeat(64),
    immutable_reference: 'terms-v1',
  },
  {
    document_id: 'privacy-v1',
    document_type: 'privacy_acknowledged' as const,
    version: '1.0',
    effective_at: '2026-01-01T00:00:00.000Z',
    content_sha256: 'b'.repeat(64),
    immutable_reference: 'privacy-v1',
  },
];

function renderInvitation() {
  return render(
    <StrictMode>
      <MemoryRouter initialEntries={['/kutsu']}>
        <Routes>
          <Route path="/kutsu" element={<InvitationPage />} />
          <Route path="/kirjaudu" element={<h1>Kirjautuminen</h1>} />
        </Routes>
      </MemoryRouter>
    </StrictMode>,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  clearInvitationToken();
  window.history.replaceState(null, document.title, '/');
});

describe('invitation security flow', () => {
  it('keeps the fragment secret out of the URL and history state, including the StrictMode replay', () => {
    window.history.replaceState(
      { invitationToken: 'history-secret', usr: { invitationToken: 'history-secret', key: 'router-key' } },
      document.title,
      '/kutsu#t=fragment-secret',
    );

    const first = captureInvitationTokenFromLocation();
    const second = captureInvitationTokenFromLocation();

    expect(first).toBe('fragment-secret');
    expect(second).toBe('fragment-secret');
    expect(window.location.hash).toBe('');
    expect(JSON.stringify(window.history.state)).not.toContain('fragment-secret');
    expect(JSON.stringify(window.history.state)).not.toContain('history-secret');
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it('does not inspect twice under StrictMode and clears the secret after MFA setup', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, document.title, '/kutsu#t=registration-secret');
    const inspect = vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: 'Esimerkkityötila',
      role: 'admin',
      flow: 'new_account',
      expires_at: future,
      accepted_documents: acceptedDocuments,
    });
    const redeem = vi.spyOn(invitationApi, 'redeem').mockResolvedValue();
    const beginAuthenticator = vi.spyOn(invitationApi, 'beginAuthenticator').mockResolvedValue({
      authenticator_id: 7,
      provisioning_uri: 'otpauth://totp/Sujuvasti:admin?secret=LOCALONLY',
      seed_text: 'LOCALONLY',
      expires_at: future,
    });
    vi.spyOn(invitationApi, 'completeAuthenticator').mockResolvedValue(['recovery-one', 'recovery-two']);

    renderInvitation();
    expect(await screen.findByLabelText('Nimi')).toBeInTheDocument();
    expect(inspect).toHaveBeenCalledTimes(1);
    expect(window.location.hash).toBe('');
    expect(getInvitationToken()).toBe('registration-secret');

    await user.type(screen.getByLabelText('Nimi'), 'Testaaja');
    await user.type(screen.getByLabelText('Salasana'), 'salasana');
    await user.type(screen.getByLabelText('Salasana uudelleen'), 'salasana');
    await user.click(screen.getByLabelText('Hyväksyn käyttöehdot.'));
    await user.click(screen.getByLabelText(/tietosuojaselosteeseen/));
    await user.click(screen.getByRole('button', { name: 'Jatka' }));

    expect(redeem).toHaveBeenCalledWith('registration-secret', 'Testaaja', 'salasana', {
      terms_accepted: 'terms-v1',
      privacy_acknowledged: 'privacy-v1',
    });
    expect(beginAuthenticator).toHaveBeenCalledTimes(1);
    expect(getInvitationToken()).toBe('');
    expect(await screen.findByAltText('Todennussovelluksen käyttöönottokoodi')).toHaveAttribute(
      'src',
      'data:image/png;base64,local-qr',
    );

    await user.click(screen.getByRole('button', { name: 'Olen lisännyt tilin sovellukseen' }));
    await user.type(screen.getByLabelText('Todennuskoodi'), '123456');
    await user.click(screen.getByRole('button', { name: 'Vahvista MFA' }));
    expect(await screen.findByText('recovery-one')).toBeInTheDocument();
    expect(screen.getByText('recovery-two')).toBeInTheDocument();
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
  });

  it('does not start MFA or disclose the invitation after an uncertain redemption', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, document.title, '/kutsu#t=uncertain-secret');
    vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: null,
      role: null,
      flow: 'new_account',
      expires_at: future,
      accepted_documents: acceptedDocuments,
    });
    const redeem = vi.spyOn(invitationApi, 'redeem').mockRejectedValue(new ApiError(503));
    const begin = vi.spyOn(invitationApi, 'beginAuthenticator');

    renderInvitation();
    await user.type(await screen.findByLabelText('Nimi'), 'Testaaja');
    await user.type(screen.getByLabelText('Salasana'), 'salasana');
    await user.type(screen.getByLabelText('Salasana uudelleen'), 'salasana');
    await user.click(screen.getByLabelText('Hyväksyn käyttöehdot.'));
    await user.click(screen.getByLabelText(/tietosuojaselosteeseen/));
    await user.click(screen.getByRole('button', { name: 'Jatka' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Rekisteröinnin tulosta ei voitu vahvistaa');
    expect(redeem).toHaveBeenCalledTimes(1);
    expect(begin).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain('uncertain-secret');
    expect(window.location.href).not.toContain('uncertain-secret');
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
  });

  it('keeps terms acceptance separate from privacy review and clears on cancellation', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, document.title, '/kutsu#t=cancel-secret');
    vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: 'Esimerkkityötila',
      role: 'worker',
      flow: 'new_account',
      expires_at: future,
      accepted_documents: acceptedDocuments,
    });

    renderInvitation();
    expect(await screen.findByLabelText('Hyväksyn käyttöehdot.')).not.toBeChecked();
    expect(screen.getByLabelText(/tietosuojaselosteeseen/)).not.toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Keskeytä' }));
    expect(await screen.findByRole('heading', { name: 'Kirjautuminen' })).toBeInTheDocument();
    expect(getInvitationToken()).toBe('');
  });

  it('refuses new-account registration when required documents are unavailable', async () => {
    window.history.replaceState(null, document.title, '/kutsu#t=missing-documents');
    vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: 'Esimerkkityötila',
      role: 'worker',
      flow: 'new_account',
      expires_at: future,
      accepted_documents: [],
    });

    renderInvitation();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Käyttöehtoasiakirjoja ei voida juuri nyt näyttää.',
    );
    expect(screen.queryByLabelText('Nimi')).not.toBeInTheDocument();
    expect(getInvitationToken()).toBe('missing-documents');
  });

  it('sends an existing-account invitation to login without redeeming it', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, document.title, '/kutsu#t=existing-account');
    const inspect = vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: 'Esimerkkityötila',
      role: 'worker',
      flow: 'existing_account',
      expires_at: future,
      accepted_documents: acceptedDocuments,
    });
    const redeem = vi.spyOn(invitationApi, 'redeem');

    renderInvitation();

    expect(await screen.findByText('Tämä kutsu liitetään olemassa olevaan tiliisi.')).toBeInTheDocument();
    expect(inspect).toHaveBeenCalledTimes(1);
    await user.click(screen.getByLabelText('Hyväksyn käyttöehdot.'));
    await user.click(screen.getByRole('button', { name: 'Siirry kirjautumiseen' }));
    expect(getInvitationDocuments('existing-account')).toBeNull();
    await user.click(screen.getByLabelText(/tietosuojaselosteeseen/));
    await user.click(screen.getByRole('button', { name: 'Siirry kirjautumiseen' }));

    expect(await screen.findByRole('heading', { name: 'Kirjautuminen' })).toBeInTheDocument();
    expect(redeem).not.toHaveBeenCalled();
    expect(getInvitationToken()).toBe('existing-account');
    expect(getInvitationDocuments('existing-account')).toEqual({
      terms_accepted: 'terms-v1',
      privacy_acknowledged: 'privacy-v1',
    });
    expect(getInvitationDocuments('other-invitation')).toBeNull();
    window.history.replaceState(null, document.title, '/kutsu#t=other-invitation');
    captureInvitationTokenFromLocation();
    expect(getInvitationDocuments('other-invitation')).toBeNull();
    expect(getInvitationDocuments('existing-account')).toBeNull();
  });

  it('refuses existing-account acceptance with incomplete document metadata', async () => {
    window.history.replaceState(null, document.title, '/kutsu#t=incomplete');
    vi.spyOn(invitationApi, 'inspect').mockResolvedValue({
      organization_name: 'Esimerkkityötila',
      role: 'worker',
      flow: 'existing_account',
      expires_at: future,
      accepted_documents: acceptedDocuments.slice(0, 1),
    });
    renderInvitation();
    expect(await screen.findByRole('alert')).toHaveTextContent('Käyttöehtoasiakirjoja ei voida juuri nyt näyttää.');
    expect(getInvitationDocuments('incomplete')).toBeNull();
  });
});
