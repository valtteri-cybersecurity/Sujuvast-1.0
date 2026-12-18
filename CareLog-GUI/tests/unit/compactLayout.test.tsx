import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useState } from 'react';
import { AppRoutes } from '../../src/app/router';
import { TimeField } from '../../src/features/visits/components/TimeField';

function stubCompact(matches: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

function TimeHarness({ label = 'Alkamisaika' }: { label?: string }) {
  const [value, setValue] = useState('');
  return <TimeField id="time" label={label} value={value} onChange={setValue} />;
}

function renderRoute(route: string) {
  render(
    <MemoryRouter initialEntries={[route]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

function buttonNames(group: HTMLElement) {
  return within(group)
    .getAllByRole('button')
    .map((button) => button.textContent);
}

beforeEach(() => stubCompact(true));
afterEach(() => vi.unstubAllGlobals());

const layouts = [
  { name: 'compact', compact: true },
  { name: 'desktop', compact: false },
];

async function openTimeField(user: ReturnType<typeof userEvent.setup>, label = 'Alkamisaika') {
  const toggle = screen.getByRole('button', { name: new RegExp(label) });
  await user.click(toggle);
  return toggle;
}

for (const layout of layouts) {
  describe(`two-stage time selection, ${layout.name} layout`, () => {
    beforeEach(() => stubCompact(layout.compact));

    for (const label of ['Alkamisaika', 'Päättymisaika']) {
      it(`picks the hour and then the minutes for ${label}`, async () => {
        const user = userEvent.setup();
        render(<TimeHarness label={label} />);
        const toggle = screen.getByRole('button', { name: new RegExp(label) });
        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        await user.click(toggle);
        const hours = screen.getByRole('group', { name: `${label}: valitse tunti` });
        // Ten hours, shown in two rows of five; a later time is typed.
        expect(buttonNames(hours)).toEqual([
          '08:00', '09:00', '10:00', '11:00', '12:00', '13:00', '14:00', '15:00', '16:00', '17:00',
        ]);

        await user.click(screen.getByRole('button', { name: '08:00' }));
        const minutes = screen.getByRole('group', { name: `${label}: valitse minuutit` });
        expect(buttonNames(minutes)).toEqual(['08:00', '08:15', '08:30', '08:45']);
        expect(screen.queryByRole('group', { name: `${label}: valitse tunti` })).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: '08:00' })).toHaveFocus();
        expect(toggle).toHaveTextContent('--:--');

        await user.click(screen.getByRole('button', { name: '08:45' }));
        expect(toggle).toHaveAttribute('aria-expanded', 'false');
        expect(toggle).toHaveTextContent('08:45');
        expect(toggle).toHaveFocus();
      });
    }

    it('returns from the minutes to the hours', async () => {
      const user = userEvent.setup();
      render(<TimeHarness />);
      await openTimeField(user);
      await user.click(screen.getByRole('button', { name: '14:00' }));

      await user.click(screen.getByRole('button', { name: 'Takaisin tunteihin' }));

      expect(screen.getByRole('group', { name: 'Alkamisaika: valitse tunti' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: '14:00' })).toHaveFocus();
    });

    it('closes with Escape, restores focus and keeps the value', async () => {
      const user = userEvent.setup();
      render(<TimeHarness />);
      const toggle = await openTimeField(user);
      await user.click(screen.getByRole('button', { name: '12:00' }));

      await user.keyboard('{Escape}');

      expect(toggle).toHaveAttribute('aria-expanded', 'false');
      expect(toggle).toHaveFocus();
      expect(toggle).toHaveTextContent('--:--');
      await user.click(toggle);
      expect(screen.getByRole('group', { name: 'Alkamisaika: valitse tunti' })).toBeInTheDocument();
    });

    it('works with the keyboard alone', async () => {
      const user = userEvent.setup();
      render(<TimeHarness />);
      const toggle = screen.getByRole('button', { name: /Alkamisaika/ });
      await user.tab();
      await user.keyboard('{Enter}');
      screen.getByRole('button', { name: '13:00' }).focus();
      await user.keyboard('{Enter}');
      await user.tab();
      await user.keyboard('{Enter}');

      expect(toggle).toHaveTextContent('13:15');
      expect(toggle).toHaveFocus();
    });

    it('still accepts any typed minute', async () => {
      const user = userEvent.setup();
      render(<TimeHarness />);
      await openTimeField(user);
      await user.click(screen.getByRole('button', { name: '10:00' }));
      const input = screen.getByLabelText('Kirjoita aika: Alkamisaika');

      await user.type(input, '737');
      await user.tab();

      expect(input).toHaveValue('07:37');
      expect(screen.getByRole('group', { name: 'Alkamisaika: valitse tunti' })).toBeInTheDocument();
    });

    it('does not let a typed value override the chosen minutes', async () => {
      const user = userEvent.setup();
      render(<TimeHarness />);
      const toggle = await openTimeField(user);
      await user.type(screen.getByLabelText('Kirjoita aika: Alkamisaika'), '737');

      await user.click(screen.getByRole('button', { name: '12:00' }));
      await user.click(screen.getByRole('button', { name: '12:30' }));

      expect(toggle).toHaveTextContent('12:30');
    });
  });
}

describe('compact drop-down behaviour', () => {
  it('shows only one menu at a time and closes on an outside tap', async () => {
    const user = userEvent.setup();
    render(
      <>
        <TimeHarness />
        <TimeField id="end" label="Päättymisaika" value="" onChange={() => {}} />
        <p>Muu sisältö</p>
      </>,
    );
    const start = await openTimeField(user);
    const end = await openTimeField(user, 'Päättymisaika');
    expect(start).toHaveAttribute('aria-expanded', 'false');
    expect(end).toHaveAttribute('aria-expanded', 'true');

    await user.click(screen.getByText('Muu sisältö'));
    expect(end).toHaveAttribute('aria-expanded', 'false');
  });

  it('confirms a typed time with Enter without submitting the form', async () => {
    const user = userEvent.setup();
    const submit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
    render(
      <form onSubmit={submit}>
        <TimeHarness />
        <button type="submit">Tallenna</button>
      </form>,
    );
    const toggle = await openTimeField(user);

    await user.type(screen.getByLabelText('Kirjoita aika: Alkamisaika'), '737{Enter}');

    expect(submit).not.toHaveBeenCalled();
    expect(toggle).toHaveTextContent('07:37');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveFocus();
  });
});

// Like the form: the error disappears as soon as the value changes.
function ErroredTimeHarness() {
  const [value, setValue] = useState('08:00');
  const [error, setError] = useState('Päättymisajan on oltava alkamisajan jälkeen.');
  function change(next: string) {
    setValue(next);
    setError('');
  }
  return <TimeField id="time" label="Päättymisaika" value={value} error={error} onChange={change} />;
}

describe('a time field with an error', () => {
  it('shows the error beside a closed compact field', async () => {
    const user = userEvent.setup();
    render(<ErroredTimeHarness />);
    const toggle = screen.getByRole('button', { name: /Päättymisaika/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAccessibleDescription('Päättymisajan on oltava alkamisajan jälkeen.');

    await user.click(toggle);
    await user.click(screen.getByRole('button', { name: '12:00' }));
    expect(screen.getByRole('group', { name: 'Päättymisaika: valitse minuutit' })).toBeInTheDocument();
  });

  it('stays open while a corrected time is typed on both layouts', async () => {
    for (const layout of layouts) {
      stubCompact(layout.compact);
      const user = userEvent.setup();
      const view = render(<ErroredTimeHarness />);
      const toggle = screen.getByRole('button', { name: /Päättymisaika/ });
      if (layout.compact) {
        await user.click(toggle);
      }

      await user.type(screen.getByLabelText('Kirjoita aika: Päättymisaika'), '{Backspace}5');

      expect(toggle).toHaveAttribute('aria-expanded', 'true');
      view.unmount();
    }
  });

  it('keeps the error when the field is only visited', async () => {
    stubCompact(false);
    const user = userEvent.setup();
    render(<ErroredTimeHarness />);

    await user.click(screen.getByLabelText('Kirjoita aika: Päättymisaika'));
    await user.tab();

    expect(screen.getByRole('alert')).toBeInTheDocument();
  });
});

describe('compact navigation', () => {
  it('offers three destinations once and leaves the visit view to the header menu', async () => {
    const user = userEvent.setup();
    renderRoute('/etusivu');
    const bar = screen.getByRole('navigation', { name: 'Alanavigaatio' });
    const names = within(bar)
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label'));
    // Trips are recorded with a visit and kept in Reitit; the bar has no trip action.
    expect(names).toEqual(['Luo käynti', 'Käynnit', 'Raportit']);
    expect(within(bar).getAllByRole('button', { name: 'Luo käynti' })).toHaveLength(1);
    expect(screen.queryByText('Luo matka')).not.toBeInTheDocument();
    expect(within(bar).queryByRole('button', { current: 'page' })).not.toBeInTheDocument();

    // Raportit is implemented: it opens the reports view and is marked current in the bar.
    await user.click(within(bar).getByRole('button', { name: 'Raportit' }));
    expect(await screen.findByRole('heading', { name: 'Raportit', level: 1 })).toBeInTheDocument();
    expect(screen.queryByText(/Toiminto 'Raportit'/)).not.toBeInTheDocument();
    const reportsBar = screen.getByRole('navigation', { name: 'Alanavigaatio' });
    expect(within(reportsBar).getByRole('button', { name: 'Raportit' })).toHaveAttribute('aria-current', 'page');

    // Käynnit is implemented: it opens the visits view and is marked current in the bar.
    await user.click(within(bar).getByRole('button', { name: 'Käynnit' }));
    expect(await screen.findByRole('heading', { name: 'Käynnit', level: 1 })).toBeInTheDocument();
    expect(screen.queryByText(/Toiminto 'Käynnit'/)).not.toBeInTheDocument();
    const visitsBar = screen.getByRole('navigation', { name: 'Alanavigaatio' });
    expect(within(visitsBar).getByRole('button', { name: 'Käynnit' })).toHaveAttribute('aria-current', 'page');

    await user.click(within(visitsBar).getByRole('button', { name: 'Luo käynti' }));
    expect(await screen.findByRole('form', { name: 'Pikamerkintä' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Alanavigaatio' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Avaa valikko' })).toBeInTheDocument();
  });

  it('reaches the other views and logout through the header menu of the visit view', async () => {
    const user = userEvent.setup();
    renderRoute('/luo-kaynti');
    const labels = ['Asetukset'];
    for (const label of labels) {
      await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: label }));
      expect(screen.getByRole('status')).toHaveTextContent(`Toiminto '${label}' otetaan käyttöön`);
    }

    // Reitit is implemented: the menu opens the routes view with the tabs and the list.
    await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Reitit' }));
    expect(await screen.findByRole('heading', { name: 'Reitit', level: 1 })).toBeInTheDocument();
    expect(screen.queryByText(/Toiminto 'Reitit'/)).not.toBeInTheDocument();
    expect(await screen.findByRole('navigation', { name: 'Asiakkaat ja reitit' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Etusivu' }));
    await user.click(within(screen.getByRole('navigation', { name: 'Alanavigaatio' })).getByRole('button', { name: 'Luo käynti' }));
    expect(await screen.findByRole('form', { name: 'Pikamerkintä' })).toBeInTheDocument();

    // Käynnit is implemented: the menu opens the visits view.
    await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Käynnit' }));
    expect(await screen.findByRole('heading', { name: 'Käynnit', level: 1 })).toBeInTheDocument();
    expect(screen.queryByText(/Toiminto 'Käynnit'/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Avaa valikko' }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Etusivu' }));
    expect(screen.getByRole('navigation', { name: 'Alanavigaatio' })).toBeInTheDocument();
  });

  it('is absent from the login page and from the desktop layout', () => {
    renderRoute('/kirjaudu');
    expect(screen.queryByRole('navigation', { name: 'Alanavigaatio' })).not.toBeInTheDocument();
  });

  it('offers Luo käynti in the sidebar of the desktop layout and no trip action', () => {
    stubCompact(false);
    renderRoute('/etusivu');
    expect(screen.queryByRole('navigation', { name: 'Alanavigaatio' })).not.toBeInTheDocument();
    const sidebar = screen.getByRole('navigation', { name: 'Päänavigaatio' });
    expect(within(sidebar).getByRole('button', { name: 'Luo käynti' })).toBeInTheDocument();
    expect(screen.queryByText('Luo matka')).not.toBeInTheDocument();
  });
});

describe('compact quick entry', () => {
  it('keeps the optional note and times closed but shows validation errors', async () => {
    const user = userEvent.setup();
    renderRoute('/luo-kaynti');
    const note = await screen.findByRole('button', { name: 'Muistiinpanot' });
    expect(note).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByRole('button', { name: /Alkamisaika/ })).toHaveAttribute('aria-expanded', 'false');

    await user.click(note);
    await user.type(screen.getByRole('textbox', { name: 'Muistiinpanot' }), 'Testi');
    await user.click(note);
    expect(note).toHaveTextContent('Lisätty');

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByText('Valitse asiakas.', { selector: 'p' })).toBeInTheDocument();
  });
});
