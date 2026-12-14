import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';

function renderRoute(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('public introduction page', () => {
  it('shows the day steps, the features, the ease of use and the sign-in', () => {
    renderRoute('/esittely');

    expect(screen.getByRole('heading', { level: 1, name: 'Näin Sujuvast helpottaa arkea' })).toBeInTheDocument();
    const steps = within(screen.getByRole('region', { name: 'Työpäivä Sujuvastin kanssa' })).getAllByRole('listitem');
    expect(steps).toHaveLength(4);
    const features = screen.getByRole('region', { name: 'Toiminnot' });
    for (const title of ['Käynnit', 'Viikkosuunnitelma', 'Asiakkaat', 'Reitit ja kilometrit', 'Kuittivarasto', 'Raportit']) {
      expect(within(features).getByRole('heading', { level: 3, name: new RegExp(`^${title}`) })).toBeInTheDocument();
    }
    expect(screen.getByRole('region', { name: 'Helppo käyttää' })).toBeInTheDocument();
    expect(within(screen.getByRole('main')).getByRole('link', { name: 'Kirjaudu sisään' })).toHaveAttribute('href', '/kirjaudu');
  });

  it('marks only the receipt storage as not in use yet', () => {
    renderRoute('/esittely');
    const marks = screen.getAllByText('Kehitteillä');
    expect(marks).toHaveLength(1);
    expect(marks[0].closest('h3')).toHaveTextContent('Kuittivarasto');
  });

  it('keeps the security section as a placeholder with its anchor', () => {
    renderRoute('/esittely#tietoturva');
    const section = screen.getByRole('region', { name: 'Tietoturva' });
    expect(section).toHaveAttribute('id', 'tietoturva');
    expect(within(section).getByText('Tietoturvaosion sisältö julkaistaan pian.')).toBeInTheDocument();
    // No security claim before the content of GUI-PUBLIC-02B is verified.
    expect(document.body.textContent).not.toContain('salattu');
    expect(document.body.textContent).not.toContain('GDPR');
  });

  it('asks nothing from the server and stores nothing', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderRoute('/esittely');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });
});
