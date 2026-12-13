import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { isDemoBuild } from '../../src/app/env';
import { AppRoutes } from '../../src/app/router';

function renderRoute(route: string) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

function stubDemoBuild() {
  vi.stubEnv('PROD', true);
  vi.stubEnv('DEV', false);
  vi.stubEnv('MODE', 'demo');
}

describe('isDemoBuild', () => {
  it('is false in the test environment', () => {
    expect(isDemoBuild()).toBe(false);
  });

  it('is false in the production build', () => {
    vi.stubEnv('PROD', true);
    vi.stubEnv('DEV', false);
    vi.stubEnv('MODE', 'production');

    expect(isDemoBuild()).toBe(false);
  });

  it('is false when the demo mode runs on the development server', () => {
    vi.stubEnv('PROD', false);
    vi.stubEnv('DEV', true);
    vi.stubEnv('MODE', 'demo');

    expect(isDemoBuild()).toBe(false);
  });

  it('is true only in the demo build', () => {
    stubDemoBuild();

    expect(isDemoBuild()).toBe(true);
  });
});

describe('static demo build', () => {
  it('replaces the credential fields with the demo entry and shows the notice', () => {
    stubDemoBuild();
    renderRoute('/kirjaudu');

    expect(screen.getByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tutustu esittelyversioon' })).toBeInTheDocument();
    expect(screen.getByText('Esittelyversio – vain esimerkkitietoja')).toBeInTheDocument();
    expect(screen.queryByLabelText('Sähköposti tai käyttäjätunnus')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Salasana')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Kirjaudu sisään' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('dev-preview-button')).not.toBeInTheDocument();
  });

  it('opens the synthetic home view from the demo entry', async () => {
    stubDemoBuild();
    const user = userEvent.setup();
    renderRoute('/kirjaudu');

    await user.click(screen.getByRole('button', { name: 'Tutustu esittelyversioon' }));

    expect(screen.getByRole('heading', { name: 'Tervetuloa' })).toBeInTheDocument();
    expect(screen.getByText('Esittelyversio – vain esimerkkitietoja')).toBeInTheDocument();
  });

  it('opens the preview views directly, as after a page reload', () => {
    stubDemoBuild();
    renderRoute('/raportit');

    expect(screen.queryByRole('heading', { name: 'Tervetuloa!' })).not.toBeInTheDocument();
    expect(screen.getByText('Esittelyversio – vain esimerkkitietoja')).toBeInTheDocument();
  });

  it('keeps the production login without the demo entry or the notice', () => {
    vi.stubEnv('PROD', true);
    vi.stubEnv('DEV', false);
    vi.stubEnv('MODE', 'production');
    renderRoute('/kirjaudu');

    expect(screen.getByLabelText('Sähköposti tai käyttäjätunnus')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Tutustu esittelyversioon' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('demo-notice')).not.toBeInTheDocument();
  });
});
