import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';
import { SessionContext } from '../../src/app/session/sessionState';
import type { SessionValue } from '../../src/app/session/sessionState';

const features = [
  ['Käynnit', 'Luo ja seuraa päivän työt helposti.'],
  ['Viikkosuunnitelma', 'Näe viikon kokonaisuus yhdellä silmäyksellä.'],
  ['Asiakkaat', 'Pidä asiakastiedot hyvässä järjestyksessä.'],
  ['Reitit ja kilometrit', 'Seuraa matkoja ja ajokilometrejä vaivattomasti.'],
  ['Kuittivarasto', 'Tallenna kuitit ja löydä ne asiakaskohtaisesti.'],
  ['Raportit', 'Muodosta yhteenvetoja ja vie tiedot eteenpäin.'],
];

function renderRoute(path: string, session: SessionValue | null = null) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <SessionContext.Provider value={session}>
        <AppRoutes />
      </SessionContext.Provider>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('public home page', () => {
  it('shows the hero, the actions and the six features', () => {
    renderRoute('/');

    expect(screen.getByRole('heading', { level: 1, name: 'Sujuvast helpottaa työpäivän hallintaa' })).toBeInTheDocument();
    const main = screen.getByRole('main');
    expect(within(main).getByRole('link', { name: 'Kirjaudu sisään' })).toHaveAttribute('href', '/kirjaudu');
    expect(within(main).getByRole('link', { name: 'Tutustu esittelyyn' })).toHaveAttribute('href', '/esittely');
    expect(screen.getByRole('heading', { level: 2, name: 'Mitä Sujuvast tarjoaa?' })).toBeInTheDocument();
    const cards = within(screen.getByRole('region', { name: 'Mitä Sujuvast tarjoaa?' })).getAllByRole('listitem');
    expect(cards).toHaveLength(6);
    for (let index = 0; index < features.length; index += 1) {
      expect(within(cards[index]).getByRole('heading', { level: 3, name: new RegExp(`^${features[index][0]}`) })).toBeInTheDocument();
      expect(within(cards[index]).getByText(features[index][1])).toBeInTheDocument();
    }
    expect(screen.getByText('Helppokäyttöinen, suomalainen, suunniteltu modernit tietoturvauhat huomioiden.')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Kannettava tietokone/ })).toBeInTheDocument();
  });

  it('marks only the receipt storage card as not in use yet', () => {
    renderRoute('/');
    const marks = screen.getAllByText('Kehitteillä');
    expect(marks).toHaveLength(1);
    expect(marks[0].closest('h3')).toHaveTextContent('Kuittivarasto');
  });

  it('makes no absolute security promise', () => {
    renderRoute('/');
    expect(screen.getByText('Vahva tietoturva on ollut Sujuvastin suunnittelun lähtökohtana alusta asti.')).toBeInTheDocument();
    expect(document.body.textContent).not.toContain('kaikissa tilanteissa');
    expect(document.body.textContent).not.toContain('Tiukka tietoturvallisuus');
  });

  it('asks nothing from the server and stores nothing', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderRoute('/');
    renderRoute('/esittely');
    renderRoute('/tietosuoja');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(document.cookie).toBe('');
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it('marks the current page in the navigation and opens the placeholder pages', async () => {
    const user = userEvent.setup();
    renderRoute('/');
    const navigation = screen.getByRole('navigation', { name: 'Sivuston valikko' });
    expect(within(navigation).getByRole('link', { name: 'Etusivu' })).toHaveAttribute('aria-current', 'page');
    expect(within(navigation).getByRole('img', { name: 'Suomeksi' })).toBeInTheDocument();

    await user.click(within(navigation).getByRole('link', { name: 'Tietosuoja' }));
    expect(screen.getByRole('heading', { level: 1, name: 'Yksityisyytesi on tärkeä.' })).toBeInTheDocument();
    expect(within(navigation).getByRole('link', { name: 'Tietosuoja' })).toHaveAttribute('aria-current', 'page');

    await user.click(within(navigation).getByRole('link', { name: 'Esittely' }));
    expect(screen.getByRole('heading', { level: 1, name: 'Näin Sujuvast helpottaa arkea' })).toBeInTheDocument();

    await user.click(within(navigation).getByRole('link', { name: 'Kirjaudu sisään' }));
    expect(screen.getByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
  });

  it('opens and closes the menu of a narrow screen', async () => {
    const user = userEvent.setup();
    renderRoute('/');
    const toggle = screen.getByRole('button', { name: 'Valikko' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAttribute('aria-controls', 'public-navigation');

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await user.click(within(screen.getByRole('navigation', { name: 'Sivuston valikko' })).getByRole('link', { name: 'Esittely' }));
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
  });

  it('offers the app to a person signed in during this visit, without asking the server', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const organization = { id: 7, name: 'Hoiva Oy', role: 'admin' };
    const session: SessionValue = {
      state: { status: 'ready', organizations: [organization], organization },
      refresh: vi.fn(),
      selectOrganization: vi.fn(),
      signOut: vi.fn(),
    };
    renderRoute('/', session);

    const entries = screen.getAllByRole('link', { name: 'Siirry sovellukseen' });
    expect(entries).toHaveLength(2);
    for (const entry of entries) {
      expect(entry).toHaveAttribute('href', '/etusivu');
    }
    expect(screen.queryByRole('link', { name: 'Kirjaudu sisään' })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(session.refresh).not.toHaveBeenCalled();
  });

  it('links the public navigation of the login page to the public pages', () => {
    renderRoute('/kirjaudu');
    expect(screen.getAllByRole('button', { name: 'Etusivu' }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole('button', { name: 'Esittely' }).length).toBeGreaterThan(0);
  });
});
