import { createRef } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { CalendarPlus, UserRound } from 'lucide-react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';
import { ActionBar } from '../../src/components/ActionBar';
import { Button } from '../../src/components/Button';
import { Card } from '../../src/components/Card';
import { DesktopSidebar } from '../../src/components/DesktopSidebar';
import { FormGrid } from '../../src/components/FormGrid';
import { FormSection } from '../../src/components/FormSection';
import { PageContainer } from '../../src/components/PageContainer';
import { PageHeader } from '../../src/components/PageHeader';
import { TopBar } from '../../src/components/TopBar';
import { LayoutNoticeContext } from '../../src/layouts/LayoutNoticeContext';

// GUI-R01: the shared layout components that every page builds on.

describe('PageContainer', () => {
  it('uses the standard content width by default', () => {
    const { container } = render(<PageContainer>Sisältö</PageContainer>);
    const page = container.firstElementChild as HTMLElement;
    expect(page).toHaveClass('page-container', 'page-container--standard');
    expect(page).not.toHaveClass('page-container--with-header');
    expect(page).toHaveTextContent('Sisältö');
  });

  it('offers the compact and the wide content width', () => {
    const { container, rerender } = render(<PageContainer width="compact">Sisältö</PageContainer>);
    expect(container.firstElementChild).toHaveClass('page-container--compact');
    rerender(<PageContainer width="wide">Sisältö</PageContainer>);
    expect(container.firstElementChild).toHaveClass('page-container--wide');
    expect(container.firstElementChild).not.toHaveClass('page-container--standard');
  });

  it('shows the header first, then the message of the layout, then the content', () => {
    const { container } = render(
      <LayoutNoticeContext.Provider value={<p data-testid="notice">Ilmoitus</p>}>
        <PageContainer header={<PageHeader title="Otsikko" />}>
          <p data-testid="content">Sisältö</p>
        </PageContainer>
      </LayoutNoticeContext.Provider>,
    );
    const page = container.firstElementChild as HTMLElement;
    expect(page).toHaveClass('page-container--with-header');
    const children = Array.from(page.children);
    expect(children[0]).toHaveClass('page-header');
    expect(children[1]).toBe(screen.getByTestId('notice'));
    expect(children[2]).toBe(screen.getByTestId('content'));
  });

  it('renders no message without a layout', () => {
    const { container } = render(<PageContainer>Sisältö</PageContainer>);
    expect((container.firstElementChild as HTMLElement).children).toHaveLength(0);
  });
});

describe('PageHeader', () => {
  it('names the page with one level-one heading, a decorative icon and optional actions', () => {
    const { container } = render(
      <PageHeader title="Luo käynti" icon={CalendarPlus}>
        <Button variant="secondary">Toiminto</Button>
      </PageHeader>,
    );
    expect(screen.getByRole('heading', { level: 1, name: 'Luo käynti' })).toBeInTheDocument();
    expect(container.querySelector('.page-header__icon')).toHaveAttribute('aria-hidden', 'true');
    expect(container.querySelector('.page-header__swoop')).toHaveAttribute('alt', '');
    const actions = container.querySelector('.page-header__actions') as HTMLElement;
    expect(within(actions).getByRole('button', { name: 'Toiminto' })).toBeInTheDocument();
  });

  it('leaves out the icon and the actions when none are given', () => {
    const { container } = render(<PageHeader title="Raportit" />);
    expect(container.querySelector('.page-header__icon')).toBeNull();
    expect(container.querySelector('.page-header__actions')).toBeNull();
  });
});

describe('Card', () => {
  it('is a labelled section by default and can be a padded plain container', () => {
    const { container, rerender } = render(
      <Card labelledBy="card-title">
        <h2 id="card-title">Kortti</h2>
      </Card>,
    );
    expect(screen.getByRole('region', { name: 'Kortti' })).toHaveClass('card');
    expect(container.querySelector('.card--padded')).toBeNull();

    rerender(
      <Card as="div" padded className="extra">
        Sisältö
      </Card>,
    );
    const card = container.firstElementChild as HTMLElement;
    expect(card.tagName).toBe('DIV');
    expect(card).toHaveClass('card', 'card--padded', 'extra');
  });
});

describe('FormSection and FormGrid', () => {
  it('gives each form part a heading with a decorative icon', () => {
    const { container } = render(
      <FormSection title="Asiakas" icon={UserRound} className="form-section--client">
        <input aria-label="Asiakas" />
      </FormSection>,
    );
    const section = container.firstElementChild as HTMLElement;
    expect(section.tagName).toBe('SECTION');
    expect(section).toHaveClass('form-section', 'form-section--client');
    expect(within(section).getByRole('heading', { level: 2, name: 'Asiakas' })).toHaveClass('form-section__title');
    expect(section.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  });

  it('names the column count of the grid in its class', () => {
    const { container, rerender } = render(<FormGrid>Osat</FormGrid>);
    expect(container.firstElementChild).toHaveClass('form-grid', 'form-grid--2');
    rerender(
      <FormGrid columns={3} className="visit-form__selection">
        Osat
      </FormGrid>,
    );
    expect(container.firstElementChild).toHaveClass('form-grid', 'form-grid--3', 'visit-form__selection');
  });
});

describe('ActionBar', () => {
  it('holds the form actions and passes its element to a ref', () => {
    const ref = createRef<HTMLDivElement>();
    render(
      <ActionBar ref={ref}>
        <Button type="submit">Tallenna</Button>
      </ActionBar>,
    );
    expect(ref.current).toHaveClass('action-bar');
    expect(within(ref.current as HTMLElement).getByRole('button', { name: 'Tallenna' })).toBeInTheDocument();
  });
});

describe('TopBar', () => {
  it('offers the shared actions and reports the chosen one', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    render(<TopBar onNavigate={onNavigate} />);
    for (const name of ['Haku', 'Ohje', 'Asetukset', 'Profiili']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument();
    }
    await user.click(screen.getByRole('button', { name: 'Ohje' }));
    expect(onNavigate).toHaveBeenCalledWith(expect.objectContaining({ id: 'help' }));
  });
});

describe('DesktopSidebar', () => {
  it('keeps settings and sign-out in their own navigation after the main links', () => {
    const { container } = render(<DesktopSidebar variant="authenticated" activeItemId="home" onNavigate={vi.fn()} />);
    const main = screen.getByRole('navigation', { name: 'Päänavigaatio' });
    const secondary = screen.getByRole('navigation', { name: 'Asetukset ja uloskirjautuminen' });
    expect(within(main).getByRole('button', { name: 'Etusivu' })).toHaveAttribute('aria-current', 'page');
    expect(within(secondary).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Asetukset',
      'Kirjaudu ulos',
    ]);
    const sidebar = container.firstElementChild as HTMLElement;
    expect(sidebar.lastElementChild).toBe(secondary);
  });

  it('has no settings or sign-out on the public sidebar', () => {
    render(<DesktopSidebar variant="public" activeItemId="home" onNavigate={vi.fn()} />);
    expect(screen.queryByRole('navigation', { name: 'Asetukset ja uloskirjautuminen' })).toBeNull();
  });
});

describe('app shell', () => {
  it('puts home and visit creation in one main area with the shared page container', () => {
    const { unmount } = render(
      <MemoryRouter initialEntries={['/etusivu']}>
        <AppRoutes />
      </MemoryRouter>,
    );
    let main = screen.getByRole('main');
    expect(main).toHaveAttribute('id', 'main-content');
    expect(main.querySelectorAll('.page-container--standard')).toHaveLength(1);
    expect(document.querySelector('.app-topbar')).not.toBeNull();
    unmount();

    render(
      <MemoryRouter initialEntries={['/luo-kaynti']}>
        <AppRoutes />
      </MemoryRouter>,
    );
    main = screen.getByRole('main');
    const page = main.querySelector('.page-container--standard') as HTMLElement;
    expect(page).toHaveClass('page-container--with-header');
    expect(within(page).getByRole('heading', { level: 1, name: 'Luo käynti' })).toBeInTheDocument();
  });

  it('shows a layout message inside the page container, below the page header', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/luo-kaynti']}>
        <AppRoutes />
      </MemoryRouter>,
    );
    const secondary =screen.getByRole('navigation', { name: 'Asetukset ja uloskirjautuminen' });
    await user.click(within(secondary).getByRole('button', { name: 'Asetukset' }));
    const message = await screen.findByText("Toiminto 'Asetukset' otetaan käyttöön seuraavassa kehitysvaiheessa.");
    const page = document.querySelector('.page-container') as HTMLElement;
    const notice = message.closest('.layout-notice') as HTMLElement;
    expect(notice.parentElement).toBe(page);
    expect(page.firstElementChild).toHaveClass('page-header');
    expect(page.children[1]).toBe(notice);
  });
});
