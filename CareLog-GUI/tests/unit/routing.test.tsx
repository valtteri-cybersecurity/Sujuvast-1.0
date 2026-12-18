import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AppRoutes } from '../../src/app/router';

function renderRoute(route: string) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

describe('application routing and navigation', () => {
  it('keeps authenticated navigation and protected data off the login page', () => {
    renderRoute('/kirjaudu');

    expect(screen.getByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Käynnit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Asiakkaat' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Kirjaudu ulos' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Hilma Virtanen/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Esittely' })).toBeInTheDocument();
    expect(screen.getByTestId('dev-preview-button')).toBeInTheDocument();
  });

  it('opens the development home preview and the visit creation view', async () => {
    const user = userEvent.setup();
    renderRoute('/kirjaudu');

    await user.click(screen.getByTestId('dev-preview-button'));
    expect(screen.getByRole('heading', { name: 'Tervetuloa' })).toBeInTheDocument();

    // Luo käynti is in the sidebar right under Etusivu; it opens the visit view and is marked.
    const sidebar = screen.getByLabelText('Päänavigaatio');
    await user.click(within(sidebar).getByRole('button', { name: 'Luo käynti' }));
    expect(screen.getByRole('heading', { name: 'Luo käynti' })).toBeInTheDocument();
    expect(within(sidebar).getByRole('button', { name: 'Luo käynti' })).toHaveAttribute('aria-current', 'page');
    expect(await screen.findByRole('form', { name: 'Pikamerkintä' })).toBeInTheDocument();
  });

  it('gives feedback for public and authenticated navigation items', async () => {
    const user = userEvent.setup();
    const firstView = renderRoute('/kirjaudu');
    await user.click(screen.getByRole('button', { name: 'Tietoturva' }));
    expect(screen.getByRole('status')).toHaveTextContent(
      "Toiminto 'Tietoturva' otetaan käyttöön seuraavassa kehitysvaiheessa.",
    );
    firstView.unmount();

    renderRoute('/etusivu');
    const secondary =screen.getByRole('navigation', { name: 'Asetukset ja uloskirjautuminen' });
    await user.click(within(secondary).getByRole('button', { name: 'Asetukset' }));
    expect(screen.getByRole('status')).toHaveTextContent(
      "Toiminto 'Asetukset' otetaan käyttöön seuraavassa kehitysvaiheessa.",
    );
  });

  it('opens the routes view from the sidebar and marks it active', async () => {
    const user = userEvent.setup();
    renderRoute('/etusivu');
    const desktopSidebar = screen.getByLabelText('Päänavigaatio');

    await user.click(within(desktopSidebar).getByRole('button', { name: 'Reitit' }));
    expect(await screen.findByRole('heading', { name: 'Reitit', level: 1 })).toBeInTheDocument();
    expect(within(desktopSidebar).getByRole('button', { name: 'Reitit' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opens the client and service views from the sidebar and marks them active', async () => {
    const user = userEvent.setup();
    renderRoute('/etusivu');
    const desktopSidebar = screen.getByLabelText('Päänavigaatio');

    await user.click(within(desktopSidebar).getByRole('button', { name: 'Asiakkaat' }));
    expect(screen.getByRole('heading', { name: 'Asiakkaat', level: 1 })).toBeInTheDocument();
    expect(within(desktopSidebar).getByRole('button', { name: 'Asiakkaat' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    await user.click(within(desktopSidebar).getByRole('button', { name: 'Palvelut' }));
    expect(screen.getByRole('heading', { name: 'Palvelut', level: 1 })).toBeInTheDocument();
    expect(within(desktopSidebar).getByRole('button', { name: 'Palvelut' })).toHaveAttribute('aria-current', 'page');
  });

  it('opens the visits view from the sidebar and marks it active', async () => {
    const user = userEvent.setup();
    renderRoute('/etusivu');
    const desktopSidebar = screen.getByLabelText('Päänavigaatio');

    await user.click(within(desktopSidebar).getByRole('button', { name: 'Käynnit' }));
    expect(await screen.findByRole('heading', { name: 'Käynnit', level: 1 })).toBeInTheDocument();
    expect(within(desktopSidebar).getByRole('button', { name: 'Käynnit' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opens the mobile drawer and returns to login on logout', async () => {
    const user = userEvent.setup();
    renderRoute('/etusivu');

    await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
    const dialog = screen.getByRole('dialog', { name: 'Päävalikko' });
    expect(within(dialog).getByRole('button', { name: 'Sulje valikko' })).toHaveFocus();

    await user.click(within(dialog).getByRole('button', { name: 'Kirjaudu ulos' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
  });
});
