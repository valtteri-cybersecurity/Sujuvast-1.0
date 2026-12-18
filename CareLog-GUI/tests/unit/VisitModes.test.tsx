import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReceiptGateway } from '../../src/features/receipts/receiptGateway';
import { VisitPage } from '../../src/features/visits/VisitPage';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import type { VisitGateway } from '../../src/features/visits/visitGateway';
import type { PlannedVisitSummary, SavedRoute } from '../../src/types/visit';

const options = {
  clients: [
    { id: 5, name: 'Testiasiakas' },
    { id: 6, name: 'Toinen testiasiakas' },
  ],
  services: [{ id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00' }],
};

// 12:30 on Tuesday 8 December 2026 in Helsinki.
const NOW = new Date('2026-12-08T10:30:00Z');

const plannedVisits: PlannedVisitSummary[] = [
  {
    id: 101,
    clientId: 5,
    serviceId: 1,
    plannedWeek: null,
    plannedDate: '2026-12-07',
    plannedAt: '2026-12-07T12:00:00.000Z',
    plannedDurationMinutes: 60,
    price: '32.00',
  },
  {
    id: 102,
    clientId: 6,
    serviceId: 1,
    plannedWeek: null,
    plannedDate: '2026-12-06',
    plannedAt: null,
    plannedDurationMinutes: null,
    price: '32.00',
  },
];

// A saved route of the test client. The way back is longer than the way there.
const testRoute: SavedRoute = {
  id: 'client-7',
  kind: 'client',
  name: 'Testireitti',
  isDefault: true,
  legs: [
    { from: 'Koti', to: 'Testikohde', distanceKm: '5.20' },
    { from: 'Testikohde', to: 'Koti', distanceKm: '5.40' },
  ],
};

type User = ReturnType<typeof userEvent.setup>;

function createGateway(overrides: Partial<VisitGateway> = {}): VisitGateway {
  return {
    isPreview: false,
    errandSearch: null,
    places: null,
    loadOptions: vi.fn().mockResolvedValue(options),
    createPlannedVisit: vi.fn().mockResolvedValue({ id: 1 }),
    loadPlannedVisits: vi.fn().mockResolvedValue(plannedVisits),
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

function renderPage(gateway: VisitGateway, receiptGateway?: ReceiptGateway) {
  render(
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={{ notify }} />}>
          <Route path="/" element={<VisitPage gateway={gateway} receiptGateway={receiptGateway} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

function createReceiptGateway(overrides: Partial<ReceiptGateway> = {}): ReceiptGateway {
  return {
    isPreview: false,
    protectedFieldsEnabled: false,
    loadReceipts: vi.fn(),
    loadClientOptions: vi.fn().mockResolvedValue([]),
    createReceipt: vi.fn().mockResolvedValue({ id: 900 }),
    uploadFile: vi.fn().mockResolvedValue(undefined),
    deleteReceipt: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

function modeButton(name: string) {
  return within(screen.getByRole('group', { name: 'Käynnin kirjaustapa' })).getByRole('button', { name });
}

async function chooseMode(user: User, name: string) {
  await user.click(modeButton(name));
}

function formOf(name: string) {
  return screen.getByRole('form', { name });
}

function completeButton() {
  return within(formOf('Merkitse toteutuneeksi')).getByRole('button', { name: /Merkitse toteutuneeksi|Tallennetaan…/ });
}

async function fillPlan(user: User) {
  await user.selectOptions(await screen.findByLabelText('Asiakas'), '5');
  await user.selectOptions(screen.getByLabelText('Palvelu'), '1');
}

async function typeTime(user: User, label: string, value: string) {
  await user.click(screen.getByRole('button', { name: new RegExp(label) }));
  const input = screen.getByLabelText(`Kirjoita aika: ${label}`);
  await user.clear(input);
  // Escape closes the choices on every layout; Enter would save the form on a wide screen.
  await user.type(input, `${value}{Escape}`);
}

/** Kirjaa matka is on by default; the route menu below it turns the route into a manual one. */
async function chooseManualRoute(user: User) {
  await user.selectOptions(screen.getByLabelText('Reitti'), 'manual');
}

/** A manual one-way route from home to the other test client. */
async function planOneWay(user: User) {
  await chooseManualRoute(user);
  await user.selectOptions(screen.getByLabelText('Määränpää'), 'Toinen testiasiakas');
  await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
}

async function addVisitReceipt(user: User, amount: string) {
  await user.click(screen.getByRole('button', { name: 'Lisää kuitti' }));
  await user.type(screen.getByLabelText('Summa (€)'), amount);
  await user.click(screen.getByRole('button', { name: 'Lisää kuitti käynnille' }));
}

async function openCompletion(user: User) {
  await screen.findByLabelText('Asiakas');
  await chooseMode(user, 'Merkitse toteutuneeksi');
  return screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ });
}

function stubCompact(matches: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('Laajanäkymä', () => {
  it('opens with the shared draft, Kirjaa matka checked and closed additional options', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await fillPlan(user);

    await chooseMode(user, 'Laajanäkymä');

    expect(formOf('Laajanäkymä')).toBeInTheDocument();
    expect(screen.getByLabelText('Asiakas')).toHaveValue('5');
    expect(screen.getByLabelText('Hinta €/h')).toHaveValue('32,00');
    expect(screen.queryByRole('heading', { name: 'Reitti' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();
    // The client has no saved route, so none is chosen.
    expect(screen.getByLabelText('Reitti')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Lisävalinnat' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByLabelText('Kiireellisyys')).not.toBeVisible();
    expect(screen.queryByLabelText(/kilometrit/)).not.toBeInTheDocument();
  });

  it('shows the planned duration', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Laajanäkymä');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('ei vielä tiedossa');

    await typeTime(user, 'Päättymisaika', '1130');

    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 2 h 30 min');
  });

  it('shows Tulos beside Kesto from the price of the form, updated at once, and sends nothing of it', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Laajanäkymä');
    const result = () => screen.getByText('Tulos').parentElement as HTMLElement;
    const price = () => screen.getByLabelText('Hinta €/h');
    // Neither a price nor an end yet: a dash and no explanation on the screen.
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');
    expect(result().querySelector('strong')?.firstChild).toHaveProperty('textContent', '–');

    await fillPlan(user);
    expect(result()).toHaveTextContent('Tulos –');
    await typeTime(user, 'Päättymisaika', '1130');
    expect(result()).toHaveTextContent('Tulos 80,00 €');

    await user.clear(price());
    await user.type(price(), '45,50');
    expect(result()).toHaveTextContent('Tulos 113,75 €');

    // 32,50 €/h for 7 minutes rounds to whole cents as the backend report does.
    await user.clear(price());
    await user.type(price(), '32,50');
    await typeTime(user, 'Päättymisaika', '0907');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 7 min');
    expect(result()).toHaveTextContent('Tulos 3,79 €');

    // An invalid price or an end before the start shows a dash.
    await user.clear(price());
    await user.type(price(), 'abc');
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 7 min');
    await user.clear(price());
    await user.type(price(), '32');
    await typeTime(user, 'Päättymisaika', '0800');
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');

    // Quick entry has no Tulos.
    await chooseMode(user, 'Pikamerkintä');
    expect(screen.queryByText('Tulos')).not.toBeInTheDocument();

    await chooseMode(user, 'Laajanäkymä');
    await typeTime(user, 'Päättymisaika', '1000');
    expect(result()).toHaveTextContent('Tulos 32,00 €');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    await screen.findByRole('heading', { name: 'Käynti tallennettu' });
    expect(gateway.createPlannedVisit).toHaveBeenCalledWith({
      client_id: 5,
      service_id: 1,
      planned_date: '2026-12-08',
      planned_at: '2026-12-08T07:00:00.000Z',
      planned_duration_minutes: 60,
      price: '32.00',
    });
  });

  it('sends the priority and the description only when they are set', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');

    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.selectOptions(screen.getByLabelText('Kiireellisyys'), '1');
    await user.type(screen.getByLabelText('Työn kuvaus'), 'Synteettinen kuvaus');
    expect(screen.getByRole('button', { name: /Lisävalinnat/ })).not.toHaveTextContent('Lisätty');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    expect(await screen.findByRole('heading', { name: 'Käynti tallennettu' })).toHaveFocus();
    expect(gateway.createPlannedVisit).toHaveBeenCalledWith({
      client_id: 5,
      service_id: 1,
      planned_date: '2026-12-08',
      planned_at: '2026-12-08T07:00:00.000Z',
      price: '32.00',
      priority: 1,
      description: 'Synteettinen kuvaus',
    });
  });

  it('never lets quick entry send the priority or the description', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.selectOptions(screen.getByLabelText('Kiireellisyys'), '3');
    await user.type(screen.getByLabelText('Työn kuvaus'), 'Ei lähetetä');

    await chooseMode(user, 'Pikamerkintä');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    // The first press only says that the details of the detailed view are left out.
    expect(screen.getByRole('status')).toHaveTextContent(
      'Laajanäkymän tiedot (kiireellisyys ja työn kuvaus) eivät tallennu pikamerkinnässä.',
    );
    expect(screen.getByRole('status')).toHaveTextContent('painamalla Tallenna käynti uudelleen');
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    await screen.findByRole('heading', { name: 'Käynti tallennettu' });
    expect(gateway.createPlannedVisit).toHaveBeenCalledTimes(1);
    const sent = vi.mocked(gateway.createPlannedVisit).mock.calls[0][0];
    expect(sent).not.toHaveProperty('priority');
    expect(sent).not.toHaveProperty('description');
  });

  it('asks again after the detailed view was visited, and lets it save the details', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');
    await chooseManualRoute(user);
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Testiasiakas');
    await chooseMode(user, 'Pikamerkintä');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByRole('status')).toHaveTextContent('Laajanäkymän tiedot (reitti)');

    await chooseMode(user, 'Laajanäkymä');
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.selectOptions(screen.getByLabelText('Kiireellisyys'), '1');
    await chooseMode(user, 'Pikamerkintä');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByRole('status')).toHaveTextContent('(kiireellisyys ja reitti)');
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();

    await chooseMode(user, 'Laajanäkymä');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    await screen.findByRole('heading', { name: 'Käynti tallennettu' });
    expect(vi.mocked(gateway.createPlannedVisit).mock.calls[0][0]).toMatchObject({ priority: 1 });
  });

  it('rejects a null character in the note and the description before sending', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    fireEvent.change(screen.getByLabelText('Muistiinpanot'), { target: { value: 'Avain\u0000naapurilla' } });
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Muistiinpanossa on merkki, jota ei voi tallentaa.');

    await chooseMode(user, 'Laajanäkymä');
    fireEvent.change(screen.getByLabelText('Muistiinpanot'), { target: { value: 'Avain naapurilla' } });
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    fireEvent.change(screen.getByLabelText('Työn kuvaus'), { target: { value: 'Kuvaus\u0000' } });
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Työn kuvauksessa on merkki, jota ei voi tallentaa.');
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();
  });

  it('focuses the first error in the order shown on a wide screen: the description before the note', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');
    fireEvent.change(screen.getByLabelText('Muistiinpanot'), { target: { value: 'Avain\u0000naapurilla' } });
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    fireEvent.change(screen.getByLabelText('Työn kuvaus'), { target: { value: 'Kuvaus\u0000' } });

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    await vi.waitFor(() => expect(screen.getByLabelText('Työn kuvaus')).toHaveFocus());
    expect(screen.getByText('Muistiinpanossa on merkki, jota ei voi tallentaa.')).toBeInTheDocument();
  });

  it('plans a manual route on the screen only and says that it was not saved', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');

    await chooseManualRoute(user);
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Toinen testiasiakas');
    await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
    await user.click(screen.getByRole('button', { name: 'Lisää välikohde' }));
    expect(screen.getByLabelText('Välikohde 1')).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Poista välikohde 1' }));
    expect(screen.queryByLabelText('Välikohde 1')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Määränpää')).toHaveFocus();
    expect(screen.getByLabelText('Osuus 1: kilometrit')).toHaveAttribute('maxlength', '12');

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    expect(await screen.findByRole('status')).toHaveTextContent(
      'Reittiä ei tallennettu, koska reittien tallennus suunnitelmaan ei ole vielä käytössä.',
    );
    expect(JSON.stringify(vi.mocked(gateway.createPlannedVisit).mock.calls[0][0])).not.toContain('Toinen');
    expect(gateway.rememberPlannedRoute).toHaveBeenCalledWith(1, {
      kind: 'manual',
      routeId: '',
      name: '',
      legs: [{ from: 'Koti', to: 'Toinen testiasiakas', distanceKm: null }],
    });
  });

  it('opens the additional options and focuses a description that is too long', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    fireEvent.change(screen.getByLabelText('Työn kuvaus'), { target: { value: '€'.repeat(21846) } });
    await user.click(screen.getByRole('button', { name: /Lisävalinnat/ }));
    expect(screen.getByRole('button', { name: /Lisävalinnat/ })).toHaveAttribute('aria-expanded', 'false');

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    expect(screen.getByRole('alert')).toHaveTextContent('Työn kuvaus on liian pitkä.');
    expect(screen.getByRole('button', { name: /Lisävalinnat/ })).toHaveAttribute('aria-expanded', 'true');
    await vi.waitFor(() => expect(screen.getByLabelText('Työn kuvaus')).toHaveFocus());
    expect(screen.getByLabelText('Työn kuvaus')).toHaveAttribute('aria-describedby', 'visit-description-error');
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();

    // The error opened the options, but it does not hold them open.
    await user.click(screen.getByRole('button', { name: /Lisävalinnat/ }));
    expect(screen.getByRole('button', { name: /Lisävalinnat/ })).toHaveAttribute('aria-expanded', 'false');
  });

  it('shows the route below Kirjaa matka on a compact screen, outside the additional options', async () => {
    stubCompact(true);
    const user = userEvent.setup();
    renderPage(createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([testRoute]) }));
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Laajanäkymä');

    const options = screen.getByRole('button', { name: /Lisävalinnat/ });
    expect(options).toHaveAttribute('aria-expanded', 'false');
    expect(options).toHaveAttribute('aria-controls', 'visit-options-panel');
    // The same button as the note button of quick entry, with no status or route on it.
    expect(options).toHaveClass('visit-note__toggle');
    expect(options).toHaveTextContent(/^Lisävalinnat$/);
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();

    // The default route of the client is chosen without typing, and its total is shown.
    await fillPlan(user);
    await vi.waitFor(() => expect(screen.getByLabelText('Reitti')).toHaveValue('client:client-7'));
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('10,6 km');
    const panel = document.getElementById('visit-options-panel') as HTMLElement;
    expect(panel).not.toContainElement(screen.getByLabelText('Reitti'));

    await chooseManualRoute(user);
    expect(screen.getByLabelText('Lähtöpaikka')).toHaveValue('Koti');
    expect(panel).not.toContainElement(screen.getByLabelText('Lähtöpaikka'));
    expect(options).toHaveAttribute('aria-expanded', 'false');
  });
});

describe('Merkitse toteutuneeksi', () => {
  it('shows a load failure of the planned visits and recovers on retry', async () => {
    const user = userEvent.setup();
    const loadPlannedVisits = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unavailable'))
      .mockResolvedValue([]);
    renderPage(createGateway({ loadPlannedVisits }));
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Merkitse toteutuneeksi');

    expect(await screen.findByRole('alert')).toHaveTextContent('Palvelu ei ole juuri nyt käytettävissä.');
    await user.click(screen.getByRole('button', { name: 'Yritä uudelleen' }));

    expect(await screen.findByText('Merkittäviä suunniteltuja käyntejä ei ole.')).toBeInTheDocument();
  });

  it('prefills the chosen visit without inventing a missing time', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    const card = await openCompletion(user);
    expect(card).toHaveAttribute('aria-pressed', 'false');
    expect(card).toHaveTextContent('Ma 7.12. klo 14:00–15:00');

    await user.click(card);

    // A visit of yesterday was not marked in time, so it ends as planned, not now.
    expect(card).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Alkamispäivä')).toHaveValue('2026-12-07');
    expect(screen.getByRole('button', { name: /Alkamisaika/ })).toHaveTextContent('14:00');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-07');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveAttribute('max', '2026-12-08');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('15:00');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 1 h');

    // No time and no length are known for this visit: nothing is invented and the end is left to the user.
    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));
    expect(screen.getByLabelText('Alkamispäivä')).toHaveValue('2026-12-06');
    expect(screen.getByRole('button', { name: /Alkamisaika/ })).toHaveTextContent('--:--');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('--:--');
    expect(screen.queryByText('Käynnin kestoa ei tiedetä. Anna päättymisaika.')).not.toBeInTheDocument();
    await typeTime(user, 'Alkamisaika', '1000');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('');
    expect(screen.getByText('Käynnin kestoa ei tiedetä. Anna päättymisaika.')).toBeInTheDocument();
  });

  it('ends a visit of today now before its planned end, and recounts until the user sets the end', async () => {
    const user = userEvent.setup();
    // Planned from 12:00 to 13:00 today; it is 12:30.
    const today = { ...plannedVisits[0], id: 104, plannedDate: '2026-12-08', plannedAt: '2026-12-08T10:00:00.000Z' };
    const withLength = {
      ...options,
      services: [{ id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00', defaultDurationMinutes: 90 }],
    };
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(withLength),
      loadPlannedVisits: vi.fn().mockResolvedValue([today, plannedVisits[1]]),
    });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-08');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('12:30');

    // The date-only visit gets the usual length of its service once its start time is known.
    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('');
    await typeTime(user, 'Alkamisaika', '1000');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-06');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('11:30');
    fireEvent.change(screen.getByLabelText('Alkamispäivä'), { target: { value: '2026-12-05' } });
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-05');

    // An end set by the user is kept when the start changes.
    await typeTime(user, 'Päättymisaika', '1200');
    await typeTime(user, 'Alkamisaika', '0900');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('12:00');
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-05');

    // Choosing a visit starts over with its default end.
    await user.click(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ }));
    expect(screen.getByLabelText('Päättymispäivä')).toHaveValue('2026-12-08');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('12:30');
  });

  it('shows Tulos from the price of the planned visit itself, which the view does not change', async () => {
    const user = userEvent.setup();
    const visits: PlannedVisitSummary[] = [
      // Planned 14:00–15:00 yesterday at 45,50 €/h, while the service now has 32,00 €/h.
      { ...plannedVisits[0], price: '45.50' },
      { ...plannedVisits[1], price: null, plannedAt: '2026-12-06T08:00:00.000Z', plannedDurationMinutes: 30 },
    ];
    const gateway = createGateway({ loadPlannedVisits: vi.fn().mockResolvedValue(visits) });
    renderPage(gateway);
    const card = await openCompletion(user);
    const result = () => screen.getByText('Tulos').parentElement as HTMLElement;
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');

    await user.click(card);
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 1 h');
    expect(result()).toHaveTextContent('Tulos 45,50 €');
    expect(screen.queryByLabelText('Hinta €/h')).not.toBeInTheDocument();

    // 1 h 45 min at 45,50 €/h is 79,625 €, rounded half up.
    await typeTime(user, 'Päättymisaika', '1545');
    expect(result()).toHaveTextContent('Tulos 79,63 €');

    // A visit without a price has a duration but no result.
    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 30 min');
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');

    await user.click(card);
    await typeTime(user, 'Päättymisaika', '1545');
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledWith(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:45:00.000Z',
    });
  });

  it('shows Tulos of a visit filled by hand from its typed price', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await openCompletion(user);
    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    const result = () => screen.getByText('Tulos').parentElement as HTMLElement;
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');

    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    await user.selectOptions(screen.getByLabelText('Palvelu'), '1');
    await typeTime(user, 'Alkamisaika', '0900');
    await typeTime(user, 'Päättymisaika', '1030');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 1 h 30 min');
    expect(result()).toHaveTextContent('Tulos 48,00 €');

    await user.clear(screen.getByLabelText('Hinta €/h'));
    await user.type(screen.getByLabelText('Hinta €/h'), '40');
    expect(result()).toHaveTextContent('Tulos 60,00 €');
    await user.clear(screen.getByLabelText('Hinta €/h'));
    expect(result()).toHaveTextContent('Tulos –ei vielä tiedossa');
  });

  it('never sends input given for one visit with another visit', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    const receiptGateway = createReceiptGateway();
    renderPage(gateway, receiptGateway);
    await openCompletion(user);
    // Input given before any visit is chosen stays.
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Ennen valintaa');
    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('Ennen valintaa');
    expect(screen.queryByText(/tyhjennettiin/)).not.toBeInTheDocument();

    await planOneWay(user);
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await addVisitReceipt(user, '4,20');
    expect(screen.getByRole('list', { name: 'Käynnin kuitit' })).toHaveTextContent('4,20');

    await user.click(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ }));

    expect(screen.getByRole('status')).toHaveTextContent(
      'Edellisen käynnin muistiinpano, kuitti ja ajettu matka tyhjennettiin.',
    );
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    expect(screen.queryByLabelText('Lähtöpaikka')).not.toBeInTheDocument();
    // Kirjaa matka starts over, on, with nothing carried from the other visit.
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();
    expect(screen.queryByRole('list', { name: 'Käynnin kuitit' })).not.toBeInTheDocument();

    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledWith(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:00:00.000Z',
    });
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    // The receipt of the other visit was never sent
    expect(receiptGateway.createReceipt).not.toHaveBeenCalled();
    expect(screen.queryByText(/Kuitti tallennettu/)).not.toBeInTheDocument();
  });

  it('empties the input of a visit that is gone after an uncertain completion', async () => {
    const user = userEvent.setup();
    const completeVisit = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unknown-outcome'))
      .mockResolvedValue(undefined);
    const loadPlannedVisits = vi
      .fn()
      .mockResolvedValueOnce(plannedVisits)
      .mockResolvedValue([plannedVisits[1]]);
    const gateway = createGateway({ completeVisit, loadPlannedVisits });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Ensimmäisen käynnin muistiinpano');
    await user.click(completeButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Merkinnän onnistumista ei voitu varmistaa.');

    // The first visit was completed after all, so the reloaded list no longer has it.
    await user.click(screen.getByRole('button', { name: 'Olen tarkistanut, yritän uudelleen' }));
    await vi.waitFor(() => expect(screen.queryByRole('button', { name: /Testipalvelu Testiasiakas/ })).not.toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));

    expect(screen.getByRole('status')).toHaveTextContent('Edellisen käynnin muistiinpano tyhjennettiin.');
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    // No length is known for this visit, so its end is given by hand.
    await typeTime(user, 'Alkamisaika', '1000');
    fireEvent.change(screen.getByLabelText('Päättymispäivä'), { target: { value: '2026-12-06' } });
    await typeTime(user, 'Päättymisaika', '1100');
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(completeVisit).toHaveBeenLastCalledWith(102, {
      started_at: '2026-12-06T08:00:00.000Z',
      ended_at: '2026-12-06T09:00:00.000Z',
    });
  });

  it('forgets the error of a removed stop and completes without a trip when no place is chosen', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);
    await user.click(screen.getByRole('button', { name: 'Lisää välikohde' }));
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Toinen testiasiakas');
    await user.click(completeButton());
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(screen.getByText('Valitse välikohde.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Poista välikohde 1' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // With no place but the start there is no route: the visit is completed without a trip.
    await user.selectOptions(screen.getByLabelText('Määränpää'), '');
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
  });

  it('rejects a null character in the note before sending', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));
    fireEvent.change(screen.getByLabelText('Muistiinpanot'), { target: { value: 'Muistiinpano\u0000' } });

    await user.click(completeButton());

    expect(screen.getByRole('alert')).toHaveTextContent('Muistiinpanossa on merkki, jota ei voi tallentaa.');
    await vi.waitFor(() => expect(screen.getByLabelText('Muistiinpanot')).toHaveFocus());
    expect(gateway.completeVisit).not.toHaveBeenCalled();
  });

  it('validates at the moment of saving and sends nothing while a value is wrong', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await openCompletion(user);

    await user.click(completeButton());
    expect(screen.getByText('Valitse käynti.')).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ })).toHaveFocus());

    await user.click(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ }));
    fireEvent.change(screen.getByLabelText('Päättymispäivä'), { target: { value: '2026-12-07' } });
    await typeTime(user, 'Päättymisaika', '1330');
    await user.click(completeButton());
    expect(screen.getByText('Päättymisajan on oltava alkamisajan jälkeen.')).toBeInTheDocument();

    // The moment of saving decides: 12:35 is in the future at 12:30, but not at 12:36.
    fireEvent.change(screen.getByLabelText('Päättymispäivä'), { target: { value: '2026-12-08' } });
    await typeTime(user, 'Päättymisaika', '1235');
    await user.click(completeButton());
    expect(screen.getByText('Päättymisaika ei voi olla tulevaisuudessa.')).toBeInTheDocument();
    expect(gateway.completeVisit).not.toHaveBeenCalled();

    vi.setSystemTime(new Date('2026-12-08T10:36:00Z'));
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledWith(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-08T10:35:00.000Z',
    });
  });

  it('focuses a wrong distance and sends nothing', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await planOneWay(user);
    await user.type(screen.getByLabelText('Osuus 1: kilometrit'), '4,567');

    await user.click(completeButton());

    expect(screen.getByText('Anna kilometrit numerona, esimerkiksi 4,8.')).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.getByLabelText('Osuus 1: kilometrit')).toHaveFocus());
    expect(gateway.completeVisit).not.toHaveBeenCalled();
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
  });

  it('completes the visit first, then saves the trip, and confirms', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    const gateway = createGateway({
      completeVisit: vi.fn(async () => {
        calls.push('complete');
      }),
      saveVisitTrip: vi.fn(async () => {
        calls.push('trip');
      }),
    });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    fireEvent.change(screen.getByLabelText('Päättymispäivä'), { target: { value: '2026-12-07' } });
    await typeTime(user, 'Päättymisaika', '1530');
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Testimuistiinpano');
    await planOneWay(user);
    await user.type(screen.getByLabelText('Osuus 1: kilometrit'), '4,8');

    await user.click(completeButton());

    expect(await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toHaveFocus();
    expect(calls).toEqual(['complete', 'trip']);
    expect(gateway.completeVisit).toHaveBeenCalledWith(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:30:00.000Z',
      note: 'Testimuistiinpano',
    });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [{ start_location: 'Koti', destination: 'Toinen testiasiakas', distance_km: '4.80' }],
    });
    expect(screen.getByRole('status')).toHaveTextContent('Matka kirjattiin: Koti → Toinen testiasiakas · 4,8 km.');
    expect(screen.queryByText(/Kehitysesikatselu/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Merkitse toinen käynti' }));
    expect(await screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ })).toHaveAttribute('aria-pressed', 'false');
  });

  it('sends no trip when no leg was entered', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledTimes(1);
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Matkaa ei kirjattu, koska reittiä ei ollut valittuna.');
  });

  it('saves every receipt of the visit after the visit, linked to it', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    const order: string[] = [];
    vi.mocked(gateway.completeVisit).mockImplementation(async () => {
      order.push('visit');
    });
    const createReceipt = vi.fn().mockImplementation(async () => {
      order.push('receipt');
      return { id: 900 };
    });
    const receiptGateway = createReceiptGateway({ createReceipt });
    renderPage(gateway, receiptGateway);
    await user.click(await openCompletion(user));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await addVisitReceipt(user, '4,20');
    await addVisitReceipt(user, '12,50');
    expect(screen.getByRole('list', { name: 'Käynnin kuitit' }).querySelectorAll('li')).toHaveLength(2);

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(screen.getByRole('status')).toHaveTextContent('2 kuittia tallennettu.');
    expect(order).toEqual(['visit', 'receipt', 'receipt']);
    const visitId = vi.mocked(gateway.completeVisit).mock.calls[0][0];
    expect(createReceipt.mock.calls[0][1]).toMatchObject({ amount: '4.20', category: 'customer', visit_id: visitId });
    expect(createReceipt.mock.calls[1][1]).toMatchObject({ amount: '12.50', visit_id: visitId });
    // A visit receipt names no client of its own, and every receipt has its own key
    expect(createReceipt.mock.calls[0][1].client_id).toBeUndefined();
    expect(createReceipt.mock.calls[0][0]).not.toBe(createReceipt.mock.calls[1][0]);
    expect(JSON.stringify(vi.mocked(gateway.completeVisit).mock.calls)).not.toContain('4.20');
  });

  it('never undoes the visit when a receipt cannot be saved', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    const createReceipt = vi.fn().mockRejectedValue(new VisitGatewayError('invalid'));
    renderPage(gateway, createReceiptGateway({ createReceipt }));
    await user.click(await openCompletion(user));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await addVisitReceipt(user, '4,20');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(screen.getByRole('status')).toHaveTextContent('Yhtä kuittia ei voitu tallentaa. Lisää se Kuittivarastossa.');
    expect(createReceipt).toHaveBeenCalledTimes(1);
  });

  it('offers no merchant, notes or file while the protection is off', async () => {
    const user = userEvent.setup();
    renderPage(createGateway(), createReceiptGateway());
    await user.click(await openCompletion(user));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Lisää kuitti' }));
    expect(screen.getByLabelText('Summa (€)')).toBeInTheDocument();
    expect(screen.queryByLabelText('Ostopaikka')).not.toBeInTheDocument();
    expect(screen.queryByText('Kuvaa kuitti')).not.toBeInTheDocument();
    // The client comes from the visit
    expect(within(screen.getByRole('group', { name: 'Kuitti' })).queryByLabelText('Asiakas')).not.toBeInTheDocument();
  });

  it('checks and sends a chosen file only after the visit when the protection is on', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    const readerSpy = vi.fn();
    vi.stubGlobal('FileReader', readerSpy);
    const receiptGateway = createReceiptGateway({ protectedFieldsEnabled: true });
    renderPage(gateway, receiptGateway);
    await user.click(await openCompletion(user));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Lisää kuitti' }));

    const camera = screen.getByLabelText('Kuvaa kuitti');
    expect(camera).toHaveAttribute('accept', 'image/*');
    expect(camera).toHaveAttribute('capture', 'environment');
    expect(screen.getByLabelText('Valitse kuva tai PDF')).toHaveAttribute('accept', 'image/jpeg,image/png,application/pdf');

    const tooLarge = new File(['x'], 'iso.jpg', { type: 'image/jpeg' });
    Object.defineProperty(tooLarge, 'size', { value: 10 * 1024 * 1024 + 1 });
    await user.upload(camera, tooLarge);
    expect(screen.getByRole('alert')).toHaveTextContent('Tiedosto on liian suuri.');

    const receipt = new File(['%PDF-1.7'], 'kuitti.pdf', { type: 'application/pdf' });
    await user.upload(screen.getByLabelText('Valitse kuva tai PDF'), receipt);
    expect(screen.getByText('kuitti.pdf')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Summa (€)'), '7');
    await user.click(screen.getByRole('button', { name: 'Lisää kuitti käynnille' }));
    // Nothing is sent before the visit is saved
    expect(receiptGateway.createReceipt).not.toHaveBeenCalled();
    expect(readerSpy).not.toHaveBeenCalled();

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(receiptGateway.uploadFile).toHaveBeenCalledWith(900, { blob: receipt, contentType: 'application/pdf' });
    expect(screen.getByRole('status')).toHaveTextContent('Kuitti tallennettu.');
    expect(window.localStorage).toHaveLength(0);
    expect(window.sessionStorage).toHaveLength(0);
  });

  it('retries only the trip when the completion succeeded and the trip failed', async () => {
    const user = userEvent.setup();
    const saveVisitTrip = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unknown-outcome'))
      .mockResolvedValue(undefined);
    const gateway = createGateway({ saveVisitTrip });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await planOneWay(user);

    await user.click(completeButton());

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Käynti on merkitty toteutuneeksi, mutta ajettua matkaa ei tallennettu.',
    );
    expect(screen.queryByRole('form', { name: 'Merkitse toteutuneeksi' })).not.toBeInTheDocument();

    // Changing the mode and coming back never offers the completion again.
    await chooseMode(user, 'Pikamerkintä');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    expect(screen.queryByRole('form', { name: 'Merkitse toteutuneeksi' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Osuus 1: määränpää')).toHaveValue('Toinen testiasiakas');

    await user.click(screen.getByRole('button', { name: 'Yritä tallentaa matka uudelleen' }));

    expect(await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' })).toBeInTheDocument();
    expect(gateway.completeVisit).toHaveBeenCalledTimes(1);
    expect(saveVisitTrip).toHaveBeenCalledTimes(2);
    expect(saveVisitTrip.mock.calls[1]).toEqual(saveVisitTrip.mock.calls[0]);
  });

  it('can finish without the trip after it failed', async () => {
    const user = userEvent.setup();
    const saveVisitTrip = vi.fn().mockRejectedValue(new VisitGatewayError('forbidden'));
    const gateway = createGateway({ saveVisitTrip });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await planOneWay(user);
    await user.click(completeButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Sinulla ei ole oikeutta tähän toimintoon.');

    await user.click(screen.getByRole('button', { name: 'Jatka tallentamatta matkaa' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Ajettua matkaa ei tallennettu.');
    expect(gateway.completeVisit).toHaveBeenCalledTimes(1);
  });

  it('locks an uncertain completion until checked, also across modes, and then reloads the list', async () => {
    const user = userEvent.setup();
    const completeVisit = vi.fn().mockRejectedValue(new VisitGatewayError('unknown-outcome'));
    const gateway = createGateway({ completeVisit });
    renderPage(gateway);
    await user.click(await openCompletion(user));

    await user.click(completeButton());
    expect(await screen.findByRole('alert')).toHaveTextContent('Merkinnän onnistumista ei voitu varmistaa.');
    expect(completeButton()).toBeDisabled();

    await chooseMode(user, 'Laajanäkymä');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    await screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ });
    expect(completeButton()).toBeDisabled();
    expect(screen.getByRole('alert')).toHaveTextContent('Merkinnän onnistumista ei voitu varmistaa.');

    const loadsBefore = vi.mocked(gateway.loadPlannedVisits).mock.calls.length;
    await user.click(screen.getByRole('button', { name: 'Olen tarkistanut, yritän uudelleen' }));
    expect(vi.mocked(gateway.loadPlannedVisits).mock.calls.length).toBe(loadsBefore + 1);
    await screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ });
    expect(completeButton()).toBeEnabled();
    expect(completeVisit).toHaveBeenCalledTimes(1);
  });

  it('reloads the list when the chosen visit is gone', async () => {
    const user = userEvent.setup();
    const completeVisit = vi.fn().mockRejectedValue(new VisitGatewayError('not-found'));
    const gateway = createGateway({ completeVisit });
    renderPage(gateway);
    await user.click(await openCompletion(user));

    await user.click(completeButton());

    expect(await screen.findByRole('alert')).toHaveTextContent('Valittua käyntiä ei enää löydy.');
    await vi.waitFor(() => expect(gateway.loadPlannedVisits).toHaveBeenCalledTimes(2));
  });

  it('opens the visit list over the form on a compact screen', async () => {
    stubCompact(true);
    const user = userEvent.setup();
    renderPage(createGateway());
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Merkitse toteutuneeksi');

    const toggle = await screen.findByRole('button', { name: 'Valitse käynti' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAttribute('aria-controls', 'complete-visit-panel');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await user.keyboard('{Escape}');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveFocus();

    await user.click(toggle);
    await user.click(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ }));

    const chosen = screen.getByRole('button', { name: /Käynti: Testipalvelu/ });
    expect(chosen).toHaveAttribute('aria-expanded', 'false');
    expect(chosen).toHaveFocus();
    expect(screen.getByLabelText('Alkamispäivä')).toHaveValue('2026-12-07');
  });
});

describe('changing the mode safely', () => {
  it('ignores a mode change while a save is in progress', async () => {
    const user = userEvent.setup();
    const createPlannedVisit = vi.fn().mockReturnValue(new Promise(() => {}));
    renderPage(createGateway({ createPlannedVisit }));
    await fillPlan(user);
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    await chooseMode(user, 'Laajanäkymä');

    expect(formOf('Pikamerkintä')).toBeInTheDocument();
    expect(modeButton('Pikamerkintä')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Tallennetaan…' })).toBeDisabled();
    expect(createPlannedVisit).toHaveBeenCalledTimes(1);
  });

  it('ignores a mode change while a completion is in progress', async () => {
    const user = userEvent.setup();
    const completeVisit = vi.fn().mockReturnValue(new Promise(() => {}));
    renderPage(createGateway({ completeVisit }));
    await user.click(await openCompletion(user));
    await user.click(completeButton());

    await chooseMode(user, 'Pikamerkintä');

    expect(formOf('Merkitse toteutuneeksi')).toBeInTheDocument();
    expect(completeButton()).toBeDisabled();
    expect(completeVisit).toHaveBeenCalledTimes(1);
  });

  it('keeps an uncertain save locked when switching between quick entry and the detailed view', async () => {
    const user = userEvent.setup();
    const createPlannedVisit = vi.fn().mockRejectedValue(new VisitGatewayError('unknown-outcome'));
    renderPage(createGateway({ createPlannedVisit }));
    await fillPlan(user);
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Tallennuksen onnistumista ei voitu varmistaa.');

    await chooseMode(user, 'Laajanäkymä');
    expect(screen.getByRole('alert')).toHaveTextContent('Tallennuksen onnistumista ei voitu varmistaa.');
    expect(screen.getByRole('button', { name: 'Tallenna käynti' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    await chooseMode(user, 'Pikamerkintä');
    expect(screen.getByRole('button', { name: 'Tallenna käynti' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Olen tarkistanut, yritän uudelleen' }));
    expect(screen.getByRole('button', { name: 'Tallenna käynti' })).toBeEnabled();
    expect(createPlannedVisit).toHaveBeenCalledTimes(1);
  });

  it('leaves nothing ready to be saved again after a successful save', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await fillPlan(user);
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    await screen.findByRole('heading', { name: 'Käynti tallennettu' });

    await chooseMode(user, 'Laajanäkymä');
    expect(screen.getByLabelText('Asiakas')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    expect(screen.getByText('Valitse asiakas.', { selector: 'p' })).toBeInTheDocument();

    await chooseMode(user, 'Pikamerkintä');
    expect(screen.getByLabelText('Asiakas')).toHaveValue('');
    expect(gateway.createPlannedVisit).toHaveBeenCalledTimes(1);
  });

  it('keeps the completion input when another mode is visited', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await user.click(await openCompletion(user));
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Säilyy');

    await chooseMode(user, 'Laajanäkymä');
    await chooseMode(user, 'Merkitse toteutuneeksi');

    expect(await screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('Säilyy');
  });
});

describe('turning the screen between the layouts', () => {
  it('keeps an open time choice and an opened note of quick entry both ways', async () => {
    // A layout that can change during the test, as when a tablet is turned.
    const layout = { compact: true };
    const listeners: Array<() => void> = [];
    vi.stubGlobal('matchMedia', () => ({
      get matches() {
        return layout.compact;
      },
      addEventListener: (_type: string, listener: () => void) => {
        listeners.push(listener);
      },
      removeEventListener: (_type: string, listener: () => void) => {
        const index = listeners.indexOf(listener);
        if (index >= 0) {
          listeners.splice(index, 1);
        }
      },
    }));
    function turnScreen(compact: boolean) {
      layout.compact = compact;
      act(() => {
        for (const listener of listeners.slice()) {
          listener();
        }
      });
    }
    const minutes = () => screen.queryByRole('group', { name: 'Päättymisaika: valitse minuutit' });

    const user = userEvent.setup();
    renderPage(createGateway());
    await fillPlan(user);
    const noteToggle = screen.getByRole('button', { name: /Muistiinpanot/ });
    await user.click(noteToggle);
    expect(noteToggle).toHaveAttribute('aria-expanded', 'true');
    await user.click(screen.getByRole('button', { name: /Päättymisaika/ }));
    const endPanel = document.getElementById('visit-times-panel') as HTMLElement;
    await user.click(within(endPanel).getByRole('button', { name: '10:00' }));
    expect(minutes()).toBeInTheDocument();

    turnScreen(false);
    expect(minutes()).toBeInTheDocument();
    expect(screen.getByLabelText('Muistiinpanot')).toBeVisible();
    expect(document.querySelector('form .visit-when')).not.toBeNull();

    turnScreen(true);
    expect(minutes()).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Muistiinpanot/ })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByLabelText('Muistiinpanot')).toBeVisible();

    // The minutes still choose the time after the turns.
    await user.click(within(endPanel).getByRole('button', { name: '10:30' }));
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('10:30');
  });
});

describe('one set of time choices for the start and the end', () => {
  async function openPlanning(user: User, mode: string) {
    await screen.findByLabelText('Asiakas');
    if (mode !== 'Pikamerkintä') {
      await chooseMode(user, mode);
    }
    return formOf(mode);
  }

  function sharedPanel() {
    return document.getElementById('visit-times-panel') as HTMLElement;
  }

  for (const mode of ['Pikamerkintä', 'Laajanäkymä']) {
    it(`${mode}: points the only set of choices at the time being chosen on a wide screen`, async () => {
      const user = userEvent.setup();
      renderPage(createGateway());
      const form = await openPlanning(user, mode);
      const start = within(form).getByRole('button', { name: /Alkamisaika/ });
      const end = within(form).getByRole('button', { name: /Päättymisaika/ });
      const panel = sharedPanel();

      // One set of choices in the form, open for the start as before.
      expect(form.querySelectorAll('.visit-time__panel')).toHaveLength(1);
      expect(form.querySelectorAll('.visit-time__hours')).toHaveLength(1);
      expect(start).toHaveAttribute('aria-controls', 'visit-times-panel');
      expect(end).toHaveAttribute('aria-controls', 'visit-times-panel');
      expect(start).toHaveAttribute('aria-expanded', 'true');
      expect(end).toHaveAttribute('aria-expanded', 'false');
      expect(start.closest('.visit-time')).toHaveAttribute('data-active', 'true');
      expect(end.closest('.visit-time')).toHaveAttribute('data-active', 'false');
      expect(panel).toHaveAttribute('data-target', 'start');
      expect(within(panel).getByRole('group', { name: 'Alkamisaika: valitse tunti' })).toBeVisible();
      expect(panel.querySelector('.visit-times__target')).toHaveTextContent('Alkamisaika');

      // Choosing the end points the same choices at the end.
      await user.click(end);
      expect(sharedPanel()).toBe(panel);
      expect(form.querySelectorAll('.visit-time__hours')).toHaveLength(1);
      expect(start).toHaveAttribute('aria-expanded', 'false');
      expect(end).toHaveAttribute('aria-expanded', 'true');
      expect(start.closest('.visit-time')).toHaveAttribute('data-active', 'false');
      expect(end.closest('.visit-time')).toHaveAttribute('data-active', 'true');
      expect(panel).toHaveAttribute('data-target', 'end');
      expect(panel.querySelector('.visit-times__target')).toHaveTextContent('Päättymisaika');
      expect(within(panel).getByRole('group', { name: 'Päättymisaika: valitse tunti' })).toBeVisible();
      expect(within(panel).queryByRole('group', { name: /Alkamisaika/ })).not.toBeInTheDocument();
      expect(screen.getByLabelText('Kirjoita aika: Päättymisaika')).toBeVisible();
      expect(screen.getByLabelText('Kirjoita aika: Alkamisaika')).not.toBeVisible();

      // The hour, then its minutes, set the end only and close the choices.
      await user.click(within(panel).getByRole('button', { name: '11:00' }));
      const minutes = within(panel).getByRole('group', { name: 'Päättymisaika: valitse minuutit' });
      const minuteNames: string[] = [];
      for (const button of within(minutes).getAllByRole('button')) {
        minuteNames.push(button.textContent || '');
      }
      expect(minuteNames).toEqual(['11:00', '11:15', '11:30', '11:45']);
      expect(form.querySelectorAll('.visit-time__hours')).toHaveLength(1);
      await user.click(within(minutes).getByRole('button', { name: '11:30' }));
      expect(end).toHaveTextContent('11:30');
      expect(start).toHaveTextContent('09:00');
      expect(end).toHaveAttribute('aria-expanded', 'false');
      expect(end).toHaveFocus();
      expect(panel).not.toBeVisible();

      // The start takes the choices back with its own hour marked; pressing it again closes them.
      await user.click(start);
      expect(within(panel).getByRole('button', { name: '09:00' })).toHaveAttribute('aria-pressed', 'true');
      expect(within(panel).getByRole('button', { name: '11:00' })).toHaveAttribute('aria-pressed', 'false');
      await user.click(start);
      expect(panel).not.toBeVisible();
      expect(start).toHaveAttribute('aria-expanded', 'false');
    });

    it(`${mode}: types either time into the shared choices and saves both`, async () => {
      const user = userEvent.setup();
      const gateway = createGateway();
      renderPage(gateway);
      const form = await openPlanning(user, mode);
      await fillPlan(user);
      await leaveTripOutIfDetailed(user, mode);

      await typeTime(user, 'Päättymisaika', '1145');
      await typeTime(user, 'Alkamisaika', '815');
      expect(within(form).getByRole('button', { name: /Alkamisaika/ })).toHaveTextContent('08:15');
      expect(within(form).getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('11:45');
      // Escape closed the choices and gave focus back to the time just typed.
      expect(within(form).getByRole('button', { name: /Alkamisaika/ })).toHaveFocus();
      expect(sharedPanel()).not.toBeVisible();

      await user.click(within(form).getByRole('button', { name: 'Tallenna käynti' }));
      await screen.findByRole('heading', { name: 'Käynti tallennettu' });
      expect(gateway.createPlannedVisit).toHaveBeenCalledWith(
        expect.objectContaining({ planned_at: '2026-12-08T06:15:00.000Z', planned_duration_minutes: 210 }),
      );
    });

    it(`${mode}: keeps the shared choices closed on a compact screen until a time is chosen`, async () => {
      stubCompact(true);
      const user = userEvent.setup();
      renderPage(createGateway());
      const form = await openPlanning(user, mode);
      const start = within(form).getByRole('button', { name: /Alkamisaika/ });
      const end = within(form).getByRole('button', { name: /Päättymisaika/ });
      const panel = sharedPanel();
      expect(form.querySelectorAll('.visit-time__hours')).toHaveLength(1);
      expect(panel).not.toBeVisible();
      expect(start).toHaveAttribute('aria-expanded', 'false');

      await user.click(start);
      expect(within(panel).getByRole('group', { name: 'Alkamisaika: valitse tunti' })).toBeVisible();
      // The end stays visible and takes the same choices over.
      await user.click(end);
      expect(form.querySelectorAll('.visit-time__hours')).toHaveLength(1);
      expect(within(panel).getByRole('group', { name: 'Päättymisaika: valitse tunti' })).toBeVisible();
      expect(end.closest('.visit-time')).toHaveAttribute('data-active', 'true');
      expect(start.closest('.visit-time')).toHaveAttribute('data-active', 'false');

      // Enter confirms a typed time in the drop-down instead of saving the form.
      const typed = screen.getByLabelText('Kirjoita aika: Päättymisaika');
      await user.type(typed, '1215{Enter}');
      expect(end).toHaveTextContent('12:15');
      expect(end).toHaveFocus();
      expect(panel).not.toBeVisible();
      expect(screen.queryByRole('heading', { name: 'Käynti tallennettu' })).not.toBeInTheDocument();

      await user.click(end);
      await user.keyboard('{Escape}');
      expect(panel).not.toBeVisible();
      expect(end).toHaveFocus();
    });

    it(`${mode}: has no hint text in the note box but keeps its heading and name`, async () => {
      const user = userEvent.setup();
      renderPage(createGateway());
      const form = await openPlanning(user, mode);
      expect(within(form).getByRole('heading', { name: 'Muistiinpanot' })).toBeInTheDocument();
      const note = within(form).getByRole('textbox', { name: 'Muistiinpanot' });
      expect(note).not.toHaveAttribute('placeholder');
      expect(form.textContent).not.toContain('Kirjaa lyhyesti');
    });

    it(`${mode}: shows the price on a wide screen before a service, unusable and empty`, async () => {
      const user = userEvent.setup();
      const gateway = createGateway();
      renderPage(gateway);
      const form = await openPlanning(user, mode);
      const price = within(form).getByLabelText('Hinta €/h');
      expect(price).toBeDisabled();
      expect(price).toHaveValue('');

      await fillPlan(user);
      expect(within(form).getByLabelText('Hinta €/h')).toBeEnabled();
      expect(within(form).getByLabelText('Hinta €/h')).toHaveValue('32,00');
      await user.click(within(form).getByRole('button', { name: 'Tallenna käynti' }));
      await screen.findByRole('heading', { name: 'Käynti tallennettu' });
      expect(gateway.createPlannedVisit).toHaveBeenCalledWith(expect.objectContaining({ price: '32.00' }));
    });

    it(`${mode}: shows the price on a compact screen only beside a chosen service`, async () => {
      stubCompact(true);
      const user = userEvent.setup();
      renderPage(createGateway());
      const form = await openPlanning(user, mode);
      expect(within(form).queryByLabelText('Hinta €/h')).not.toBeInTheDocument();
      await fillPlan(user);
      expect(within(form).getByLabelText('Hinta €/h')).toHaveValue('32,00');
    });

    it(`${mode}: locks every field while a save is in progress, so nothing typed then is lost`, async () => {
      const user = userEvent.setup();
      let finishSave: (value: { id: number }) => void = () => {};
      const createPlannedVisit = vi.fn().mockReturnValue(
        new Promise<{ id: number }>((resolve) => {
          finishSave = resolve;
        }),
      );
      renderPage(createGateway({ createPlannedVisit }));
      const form = await openPlanning(user, mode);
      await fillPlan(user);
      await user.type(within(form).getByRole('textbox', { name: 'Muistiinpanot' }), 'Ennen tallennusta');

      await user.click(within(form).getByRole('button', { name: 'Tallenna käynti' }));
      expect(createPlannedVisit).toHaveBeenCalledTimes(1);
      const note = within(form).getByRole('textbox', { name: 'Muistiinpanot' });
      const locked = [
        within(form).getByLabelText('Asiakas'),
        within(form).getByLabelText('Palvelu'),
        within(form).getByLabelText('Hinta €/h'),
        within(form).getByRole('button', { name: 'Huomenna' }),
        within(form).getByRole('button', { name: /Alkamisaika/ }),
        within(form).getByRole('button', { name: /Päättymisaika/ }),
        within(form).getByLabelText('Kirjoita aika: Alkamisaika'),
        note,
      ];
      for (const hour of within(sharedPanel()).getAllByRole('button')) {
        locked.push(hour);
      }
      for (const field of locked) {
        expect(field).toBeDisabled();
      }
      await user.type(note, ' ja sen aikana');
      expect(note).toHaveValue('Ennen tallennusta');

      await act(async () => {
        finishSave({ id: 1 });
      });
      expect(await screen.findByRole('heading', { name: 'Käynti tallennettu' })).toBeInTheDocument();
    });
  }

  it('leaves the completion view its own time fields', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    const card = await openCompletion(user);
    await user.click(card);
    const form = formOf('Merkitse toteutuneeksi');
    expect(form.querySelector('.visit-times')).toBeNull();
    expect(form.querySelectorAll('.visit-time__panel').length).toBeGreaterThanOrEqual(2);
    const panels = new Set<string>();
    for (const toggle of form.querySelectorAll('.visit-time__toggle')) {
      panels.add(toggle.getAttribute('aria-controls') || '');
    }
    expect(panels.size).toBe(form.querySelectorAll('.visit-time__toggle').length);
    expect(within(form).getByRole('textbox', { name: 'Muistiinpanot' })).toHaveAttribute(
      'placeholder',
      'Kirjaa lyhyesti, mitä tehtiin, ostokset, asiat tai havainnot…',
    );
  });
});

/** The detailed view checks Kirjaa matka by default; these tests leave the trip out. */
async function leaveTripOutIfDetailed(user: User, mode: string) {
  if (mode === 'Laajanäkymä') {
    await user.click(screen.getByLabelText('Kirjaa matka'));
  }
}

describe('the detailed view after a failed save', () => {
  it('brings the error and the save button into view, as quick entry does', async () => {
    const user = userEvent.setup();
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    try {
      const createPlannedVisit = vi.fn().mockRejectedValue(new VisitGatewayError('forbidden'));
      renderPage(createGateway({ createPlannedVisit }));
      await fillPlan(user);
      await chooseMode(user, 'Laajanäkymä');
      await user.click(screen.getByLabelText('Kirjaa matka'));
      scrollIntoView.mockClear();

      await user.click(within(formOf('Laajanäkymä')).getByRole('button', { name: 'Tallenna käynti' }));

      expect(await screen.findByRole('alert')).toHaveTextContent('Sinulla ei ole oikeutta tähän toimintoon.');
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
      const revealed = scrollIntoView.mock.contexts[scrollIntoView.mock.contexts.length - 1] as HTMLElement;
      expect(revealed).toHaveClass('action-bar');
      expect(within(revealed).getByRole('button', { name: 'Tallenna käynti' })).toBeInTheDocument();
    } finally {
      delete (HTMLElement.prototype as Partial<HTMLElement>).scrollIntoView;
    }
  });
});

describe('the order of the additional options and the note', () => {
  it('keeps each open part right after its own button in the page order', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Laajanäkymä');
    // The order of the page is the order of the keyboard: the options button, its fields, then
    // the note and its box. The phone layout keeps this order on screen (gui08.spec.ts).
    const form = formOf('Laajanäkymä');
    const optionsButton = within(form).getByRole('button', { name: /Lisävalinnat/ });
    const priority = within(form).getByLabelText('Kiireellisyys');
    const description = within(form).getByLabelText('Työn kuvaus');
    const note = within(form).getByRole('textbox', { name: 'Muistiinpanot' });
    const parts = [optionsButton, priority, description, note];
    for (let index = 1; index < parts.length; index += 1) {
      const order = parts[index - 1].compareDocumentPosition(parts[index]);
      expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });
});
