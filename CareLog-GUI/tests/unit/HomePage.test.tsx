import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { AppRoutes } from '../../src/app/router';

describe('HomePage', () => {
  it('renders all synthetic sections and industry-independent wording', () => {
    const { container } = render(
      <MemoryRouter initialEntries={['/etusivu']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <AppRoutes />
      </MemoryRouter>,
    );

    expect(screen.getByRole('heading', { name: 'Tänään' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Tämän viikon yhteenveto' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Tulevat käynnit' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Viikon yhteenveto' })).toBeInTheDocument();
    expect(screen.getByText('Kauppa-asiointi – Hilma Virtanen')).toBeInTheDocument();
    expect(screen.getByText('Tavaroiden kotiinkanto – Hilma Virtanen')).toBeInTheDocument();
    expect(screen.getByText('Asiakaskäynti – Esimerkkiasiakas 1')).toBeInTheDocument();
    expect(screen.getByText('780,00 €')).toBeInTheDocument();
    expect(screen.getByText('6 h 45 min')).toBeInTheDocument();
    expect(screen.getByText('Päivän tulos (€)')).toBeInTheDocument();
    expect(screen.getByText('Viikon tulos (€)')).toBeInTheDocument();
    expect(screen.getByText('Tulo')).toBeInTheDocument();
    expect(screen.getByText('Tulos (€)')).toBeInTheDocument();
    expect(screen.getByText('148,50 €')).toBeInTheDocument();
    expect(screen.getAllByText('645,00 €')).toHaveLength(2);

    const content = container.textContent?.toLocaleLowerCase('fi') ?? '';
    const forbiddenTerms = ['potilas', 'sairaala', 'hoiva', 'hoitaja', 'lääkäri', 'lääke'];
    for (const term of forbiddenTerms) {
      expect(content).not.toContain(term);
    }
  });
});
