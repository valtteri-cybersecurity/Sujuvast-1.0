import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { VisitPage } from '../../src/features/visits/VisitPage';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import type { VisitGateway } from '../../src/features/visits/visitGateway';

const options = {
  clients: [{ id: 5, name: 'Testiasiakas' }],
  services: [{ id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00' }],
};

function createGateway(overrides: Partial<VisitGateway> = {}): VisitGateway {
  return {
    isPreview: false,
    errandSearch: null,
    places: null,
    loadOptions: vi.fn().mockResolvedValue(options),
    createPlannedVisit: vi.fn().mockResolvedValue({ id: 1 }),
    loadPlannedVisits: vi.fn().mockResolvedValue([]),
    completeVisit: vi.fn().mockResolvedValue(undefined),
    saveVisitTrip: vi.fn().mockResolvedValue(undefined),
    createCompletedVisit: vi.fn().mockResolvedValue({ id: 900 }),
    loadClientRoutes: vi.fn().mockResolvedValue([]),
    loadOwnRoutes: vi.fn().mockResolvedValue(null),
    rememberPlannedRoute: vi.fn().mockResolvedValue(false),
    loadPlannedRoute: vi.fn().mockResolvedValue(null),
    ...overrides,
  };
}

const notify = vi.fn();

function renderPage(gateway: VisitGateway) {
  render(
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={{ notify }} />}>
          <Route path="/" element={<VisitPage gateway={gateway} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

async function fillRequired(user: ReturnType<typeof userEvent.setup>) {
  await user.selectOptions(await screen.findByLabelText('Asiakas'), '5');
  await user.selectOptions(screen.getByLabelText('Palvelu'), '1');
}

function saveButton() {
  return screen.getByRole('button', { name: 'Tallenna käynti' });
}

describe('Pikamerkintä', () => {
  it('shows the three modes and no summary or additional options', async () => {
    renderPage(createGateway());
    await screen.findByLabelText('Asiakas');

    expect(screen.getByRole('button', { name: 'Pikamerkintä' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Laajanäkymä' })).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Merkitse toteutuneeksi' })).toBeInTheDocument();
    expect(screen.queryByText(/Yhteenveto|Lisävalinnat|valinnainen/i)).not.toBeInTheDocument();
  });

  it('validates required fields in Finnish and saves nothing', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await screen.findByLabelText('Asiakas');

    await user.click(saveButton());

    expect(screen.getByText('Valitse asiakas.', { selector: 'p' })).toBeInTheDocument();
    expect(screen.getByText('Valitse palvelu.', { selector: 'p' })).toBeInTheDocument();
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();
  });

  it('clears a field error when the field is edited', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await screen.findByLabelText('Asiakas');
    await user.click(saveButton());

    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');

    expect(screen.queryByText('Valitse asiakas.', { selector: 'p' })).not.toBeInTheDocument();
    expect(screen.getByText('Valitse palvelu.', { selector: 'p' })).toBeInTheDocument();
  });

  it('prefills the hourly price, saves and confirms', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillRequired(user);
    expect(screen.getByLabelText('Hinta €/h')).toHaveValue('32,00');

    await user.click(screen.getByRole('group', { name: 'Alkamisaika: valitse tunti' }).querySelectorAll('button')[2]);
    await user.click(screen.getByRole('button', { name: '10:00' }));
    await user.click(saveButton());

    expect(await screen.findByRole('heading', { name: 'Käynti tallennettu' })).toHaveFocus();
    expect(screen.queryByText(/Kehitysesikatselu/)).not.toBeInTheDocument();
    expect(gateway.createPlannedVisit).toHaveBeenCalledWith({
      client_id: 5,
      service_id: 1,
      planned_date: expect.any(String),
      planned_at: expect.any(String),
      price: '32.00',
    });
    const sent = vi.mocked(gateway.createPlannedVisit).mock.calls[0][0];
    expect(new Date(sent.planned_at).toLocaleTimeString('en-GB', { timeZone: 'Europe/Helsinki' })).toBe('10:00:00');

    await user.click(screen.getByRole('button', { name: 'Luo uusi käynti' }));
    expect(screen.getByLabelText('Asiakas')).toHaveValue('');
  });

  it('keeps the entered values when another mode is chosen', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await fillRequired(user);

    await user.click(screen.getByRole('button', { name: 'Laajanäkymä' }));

    // The detailed view opens with the same draft instead of a notice.
    expect(screen.getByRole('form', { name: 'Laajanäkymä' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Laajanäkymä' })).toHaveAttribute('aria-pressed', 'true');
    expect(notify).not.toHaveBeenCalledWith(expect.stringContaining('otetaan käyttöön'));
    expect(screen.getByLabelText('Asiakas')).toHaveValue('5');
    expect(screen.getByLabelText('Palvelu')).toHaveValue('1');

    await user.click(screen.getByRole('button', { name: 'Pikamerkintä' }));
    expect(screen.getByRole('form', { name: 'Pikamerkintä' })).toBeInTheDocument();
    expect(screen.getByLabelText('Asiakas')).toHaveValue('5');
    expect(screen.getByLabelText('Hinta €/h')).toHaveValue('32,00');
  });

  it('sends only one request while a save is in progress', async () => {
    const user = userEvent.setup();
    const createPlannedVisit = vi.fn().mockReturnValue(new Promise(() => {}));
    renderPage(createGateway({ createPlannedVisit }));
    await fillRequired(user);

    await user.dblClick(saveButton());

    expect(createPlannedVisit).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Tallennetaan…' })).toBeDisabled();
  });

  it('never confirms a failed save and keeps the form', async () => {
    const user = userEvent.setup();
    const createPlannedVisit = vi.fn().mockRejectedValue(new VisitGatewayError('forbidden'));
    renderPage(createGateway({ createPlannedVisit }));
    await fillRequired(user);

    await user.click(saveButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Sinulla ei ole oikeutta tähän toimintoon.');
    expect(screen.queryByRole('heading', { name: 'Käynti tallennettu' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Asiakas')).toHaveValue('5');
  });

  it('blocks a retry after an uncertain save until the user has checked', async () => {
    const user = userEvent.setup();
    const createPlannedVisit = vi.fn().mockRejectedValue(new VisitGatewayError('unknown-outcome'));
    renderPage(createGateway({ createPlannedVisit }));
    await fillRequired(user);

    await user.click(saveButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Tallennuksen onnistumista ei voitu varmistaa.');
    expect(saveButton()).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Olen tarkistanut, yritän uudelleen' }));
    expect(saveButton()).toBeEnabled();
    expect(createPlannedVisit).toHaveBeenCalledTimes(1);
  });

  it('shows a load failure and recovers on retry', async () => {
    const user = userEvent.setup();
    const loadOptions = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unauthorized'))
      .mockResolvedValue(options);
    renderPage(createGateway({ loadOptions }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Istunto on päättynyt.');
    await user.click(screen.getByRole('button', { name: 'Yritä uudelleen' }));

    expect(await screen.findByLabelText('Asiakas')).toBeInTheDocument();
  });

  it('stores nothing in browser storage', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await fillRequired(user);
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Testimuistiinpano');
    await user.click(saveButton());
    await screen.findByRole('heading', { name: 'Käynti tallennettu' });

    expect(window.localStorage).toHaveLength(0);
    expect(window.sessionStorage).toHaveLength(0);
  });
});
