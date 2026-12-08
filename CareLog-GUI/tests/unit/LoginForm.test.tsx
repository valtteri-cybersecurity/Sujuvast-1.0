import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { LoginForm } from '../../src/features/auth/LoginForm';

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
    render(<LoginForm />);

    await user.type(screen.getByLabelText('Sähköposti tai käyttäjätunnus'), 'testaaja');
    await user.type(screen.getByLabelText('Salasana'), 'synteettinen-salasana');
    await user.click(screen.getByRole('button', { name: 'Kirjaudu sisään' }));

    expect(await screen.findByText('Kirjautumispalvelu ei ole vielä yhdistetty taustajärjestelmään.')).toBeInTheDocument();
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
});
