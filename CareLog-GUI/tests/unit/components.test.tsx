import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CalendarDays, Mail, Plus } from 'lucide-react';
import { describe, expect, it, vi } from 'vitest';
import { BrandLogo } from '../../src/components/BrandLogo';
import { Button } from '../../src/components/Button';
import { FormField } from '../../src/components/FormField';
import { PasswordInput } from '../../src/components/PasswordInput';
import { SummaryCard } from '../../src/components/SummaryCard';
import { TextInput } from '../../src/components/TextInput';
import type { SummaryCardData } from '../../src/types/home';

describe('shared components', () => {
  it('provides an accessible button and forwards click behavior', async () => {
    const user = userEvent.setup();
    const onClick = vi.fn();
    render(<Button icon={Plus} onClick={onClick}>Lisää toiminto</Button>);

    const button = screen.getByRole('button', { name: 'Lisää toiminto' });
    await user.click(button);

    expect(onClick).toHaveBeenCalledOnce();
    expect(button).toHaveClass('button--primary');
  });

  it('associates a text input, label and validation error', () => {
    render(
      <FormField id="identifier" label="Sähköposti tai käyttäjätunnus" error="Syötä sähköpostiosoite tai käyttäjätunnus.">
        <TextInput
          id="identifier"
          icon={Mail}
          invalid
          describedBy="identifier-error"
          aria-label="Sähköposti tai käyttäjätunnus"
        />
      </FormField>,
    );

    const input = screen.getByLabelText('Sähköposti tai käyttäjätunnus');
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAccessibleDescription('Syötä sähköpostiosoite tai käyttäjätunnus.');
    expect(screen.getByRole('alert')).toHaveTextContent('Syötä sähköpostiosoite tai käyttäjätunnus.');
  });

  it('toggles password visibility with changing accessible labels', async () => {
    const user = userEvent.setup();
    render(<PasswordInput aria-label="Salasana" defaultValue="synteettinen" />);

    const input = screen.getByLabelText('Salasana');
    const showButton = screen.getByRole('button', { name: 'Näytä salasana' });
    expect(input).toHaveAttribute('type', 'password');

    await user.click(showButton);
    expect(input).toHaveAttribute('type', 'text');
    expect(screen.getByRole('button', { name: 'Piilota salasana' })).toHaveAttribute('aria-pressed', 'true');

    await user.click(screen.getByRole('button', { name: 'Piilota salasana' }));
    expect(input).toHaveAttribute('type', 'password');
  });

  it('renders summary card metrics as a description list', () => {
    const data: SummaryCardData = {
      id: 'test',
      title: 'Tänään',
      subtitle: 'Tiistai 21. tammikuuta',
      metrics: [
        { id: 'visits', label: 'Käyntejä', value: '4', icon: CalendarDays },
      ],
    };
    render(<SummaryCard data={data} />);

    expect(screen.getByRole('heading', { name: 'Tänään' })).toBeInTheDocument();
    expect(screen.getByText('Käyntejä')).toBeInTheDocument();
    expect(screen.getByText('4')).toBeInTheDocument();
    expect(screen.getByText('Tiistai 21. tammikuuta')).toBeInTheDocument();
  });

  it('renders the burgundy card logo without flower imagery', () => {
    const { container } = render(<BrandLogo variant="burgundy" />);

    expect(screen.getByRole('img', { name: 'Sujuvast' })).toHaveClass('brand-logo--burgundy');
    expect(container.querySelector('.brand-logo__heart')).toBeInTheDocument();
    expect(container.querySelector('.brand-logo__swoop')).toBeInTheDocument();
    expect(container.querySelector('image')).not.toBeInTheDocument();
  });
});
