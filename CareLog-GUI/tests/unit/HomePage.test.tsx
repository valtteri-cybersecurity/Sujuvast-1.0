import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AppRoutes } from '../../src/app/router';

describe('HomePage', () => {
  it('renders all synthetic sections and industry-independent wording', async () => {
    const { container } = render(
      <MemoryRouter initialEntries={['/etusivu']}>
        <AppRoutes />
      </MemoryRouter>,
    );

    // The preview data is loaded through the home gateway.
    expect(await screen.findByRole('heading', { name: 'Tänään' })).toBeInTheDocument();
    // The greeting and the three tiles of today, as on the laptop screen of the public page.
    expect(screen.getByRole('heading', { level: 1, name: 'Tervetuloa' })).toBeInTheDocument();
    expect(screen.getByText('Tässä päivän tilanne yhdellä silmäyksellä.')).toBeInTheDocument();
    expect(screen.getByText('Tämän päivän käynnit')).toBeInTheDocument();
    expect(screen.getByText('Ajetut kilometrit')).toBeInTheDocument();
    expect(screen.getByText('28 km')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Tulevat käynnit' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Viikon yhteenveto' })).toBeInTheDocument();
    expect(screen.getByText('Kauppa-asiointi – Hilma Virtanen')).toBeInTheDocument();
    expect(screen.getByText('Tavaroiden kotiinkanto – Hilma Virtanen')).toBeInTheDocument();
    expect(screen.getByText('Asiakaskäynti – Esimerkkiasiakas 1')).toBeInTheDocument();
    expect(screen.getByText('780,00 €')).toBeInTheDocument();
    expect(screen.getByText('6 h 45 min')).toBeInTheDocument();
    expect(screen.getByText('Päivän tulos')).toBeInTheDocument();
    expect(screen.getByText('Tulo')).toBeInTheDocument();
    expect(screen.getByText('Tulos')).toBeInTheDocument();
    expect(screen.getByText('148,50 €')).toBeInTheDocument();
    expect(screen.getAllByText('645,00 €')).toHaveLength(1);

    // Luo matka is gone, and Luo käynti is in the sidebar right under Etusivu, not in the content.
    expect(screen.queryByText('Luo matka')).not.toBeInTheDocument();
    expect(within(screen.getByRole('main')).queryByRole('button', { name: 'Luo käynti' })).not.toBeInTheDocument();
    const sidebar = screen.getByRole('navigation', { name: 'Päänavigaatio' });
    const items = within(sidebar)
      .getAllByRole('button')
      .map((button) => button.textContent);
    expect(items.slice(0, 2)).toEqual(['Etusivu', 'Luo käynti']);

    const content = container.textContent?.toLocaleLowerCase('fi') ?? '';
    const forbiddenTerms = ['potilas', 'sairaala', 'hoiva', 'hoitaja', 'lääkäri', 'lääke'];
    for (const term of forbiddenTerms) {
      expect(content).not.toContain(term);
    }
  });
});
