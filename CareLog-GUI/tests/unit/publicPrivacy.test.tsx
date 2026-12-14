import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';

const outline = [
  'Rekisterinpitäjä ja käsittelyroolit',
  'Käsiteltävät henkilötiedot',
  'Käyttötarkoitukset ja käsittelyperusteet',
  'Henkilötietojen lähteet',
  'Kutsumanimimalli',
  'Sijaintitietojen käsittely',
  'Kuitit ja tiedostoliitteet',
  'Tietojen vastaanottajat',
  'Kansainväliset siirrot',
  'Säilytysajat',
  'Tietojen suojaaminen',
  'Evästeet ja selaimen tallennustila',
  'Tietojen antamisen edellytykset',
  'Automaattinen päätöksenteko ja profilointi',
  'Rekisteröidyn oikeudet',
  'Oikeuksien käyttäminen',
  'Valvontaviranomainen',
  'Tietosuojaselosteen versio ja muutokset',
  'Yhteydenottotiedot',
];

function renderPrivacy() {
  return render(
    <MemoryRouter initialEntries={['/tietosuoja']}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('public privacy page (development draft)', () => {
  it('has the heading and the introduction of the owner', () => {
    renderPrivacy();
    expect(screen.getByRole('heading', { level: 1, name: 'Yksityisyytesi on tärkeä.' })).toBeInTheDocument();
    expect(
      screen.getByText(
        'Tällä sivulla kerromme Sujuvastin henkilötietojen käsittelystä, tietojen käyttötarkoituksista sekä henkilötietojen käsittelyyn liittyvistä oikeuksista.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Tietosuojan yleiskuva' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Tietosuojaseloste' })).toBeInTheDocument();
  });

  it('follows the 22-point outline with a contents list of anchors', () => {
    renderPrivacy();
    const contents = screen.getByRole('navigation', { name: 'Sisällysluettelo' });
    const links = within(contents).getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(outline);
    for (const link of links) {
      const id = link.getAttribute('href')?.slice(1) ?? '';
      const section = document.getElementById(id);
      expect(section).not.toBeNull();
      expect(within(section as HTMLElement).getByRole('heading', { level: 3 })).toHaveTextContent(link.textContent ?? '');
    }
  });

  it('is readable as plain text, without cards that open', () => {
    const { container } = renderPrivacy();
    const article = container.querySelector('.public-privacy') as HTMLElement;
    expect(article.querySelectorAll('details, summary, button, [aria-expanded]')).toHaveLength(0);
  });

  it('writes only verified sections and marks the rest as unfinished', () => {
    renderPrivacy();
    expect(screen.getByText('Luonnos. Seloste täydennetään ja tarkistetaan ennen julkaisua.')).toBeInTheDocument();
    // The overview and 17 of the 19 sections wait for the GUI-PUBLIC-03B content.
    expect(screen.getAllByText('Täydennetään ennen julkaisua.')).toHaveLength(18);
    const cookies = document.getElementById('evasteet') as HTMLElement;
    expect(within(cookies).getByText(/vain palvelun toiminnalle välttämättömiä evästeitä/)).toBeInTheDocument();
    expect(within(cookies).getByText(/ei tallenna tietoja selaimen tallennustilaan/)).toBeInTheDocument();
    const decisions = document.getElementById('automaattinen-paatoksenteko') as HTMLElement;
    expect(within(decisions).getByText(/ei tee henkilöä koskevia 22 artiklassa tarkoitettuja automaattisia päätöksiä/)).toBeInTheDocument();
    expect(within(decisions).getByText(/liian monien yritysten estäminen, toimivat automaattisesti/)).toBeInTheDocument();
  });

  it('makes no invented or absolute claim', () => {
    renderPrivacy();
    const text = document.body.textContent ?? '';
    for (const forbidden of ['GDPR', 'anonyymi', 'salattu', 'salataan', 'täysin turvallinen', '@', 'päivää', 'vuotta']) {
      expect(text).not.toContain(forbidden);
    }
  });

  it('links to the security section of the introduction page', () => {
    renderPrivacy();
    expect(screen.getByRole('link', { name: 'Esittely-sivun tietoturvaosiossa' })).toHaveAttribute('href', '/esittely#tietoturva');
  });

  it('asks nothing from the server and needs no sign-in', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderPrivacy();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.queryByRole('heading', { name: 'Tervetuloa!' })).not.toBeInTheDocument();
  });
});
