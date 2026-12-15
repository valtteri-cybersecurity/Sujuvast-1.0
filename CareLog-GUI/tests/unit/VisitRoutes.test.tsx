import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReceiptGateway } from '../../src/features/receipts/receiptGateway';
import { VisitPage } from '../../src/features/visits/VisitPage';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import type { PlaceBook, VisitGateway } from '../../src/features/visits/visitGateway';
import type { PlannedVisitSummary, SavedRoute } from '../../src/types/visit';

// Travel, routes, errand places, manual completion and the fixed completion defects (GUI-04).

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

// Saved routes of the test client: the home visit and a shop errand. The way back is longer.
const homeRoute: SavedRoute = {
  id: 'client-7',
  kind: 'client',
  name: 'Kotikäynti',
  isDefault: true,
  legs: [
    { from: 'Koti', to: 'Testiasiakas', distanceKm: '5.20' },
    { from: 'Testiasiakas', to: 'Koti', distanceKm: '5.40' },
  ],
};

const otherRoute: SavedRoute = {
  id: 'client-8',
  kind: 'client',
  name: 'Toinen reitti',
  isDefault: false,
  legs: [
    { from: 'Koti', to: 'Kauppa', distanceKm: '2.00' },
    { from: 'Kauppa', to: 'Koti', distanceKm: '2.50' },
  ],
};

const sharedRoute: SavedRoute = {
  id: 'own-3',
  kind: 'own',
  name: 'Yhteinen kierros',
  isDefault: false,
  clientIds: [5, 6],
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

async function chooseMode(user: User, name: string) {
  await user.click(within(screen.getByRole('group', { name: 'Käynnin kirjaustapa' })).getByRole('button', { name }));
}

function completeButton() {
  const form = screen.getByRole('form', { name: 'Merkitse toteutuneeksi' });
  return within(form).getByRole('button', { name: /Merkitse toteutuneeksi|Tallennetaan…/ });
}

async function fillPlan(user: User) {
  await user.selectOptions(await screen.findByLabelText('Asiakas'), '5');
  await user.selectOptions(screen.getByLabelText('Palvelu'), '1');
}

async function typeTime(user: User, label: string, value: string) {
  await user.click(screen.getByRole('button', { name: new RegExp(label) }));
  const input = screen.getByLabelText(`Kirjoita aika: ${label}`);
  await user.clear(input);
  await user.type(input, `${value}{Escape}`);
}

function routeMenu() {
  return screen.getByLabelText('Reitti');
}

function optionTexts(select: HTMLElement): string[] {
  const texts: string[] = [];
  for (const option of within(select).getAllByRole('option')) {
    texts.push(option.textContent || '');
  }
  return texts;
}

async function chooseManualRoute(user: User) {
  await user.selectOptions(routeMenu(), 'manual');
}

function completionOptions() {
  return document.getElementById('complete-options-panel') as HTMLElement;
}

async function openOptions(user: User) {
  const toggle = screen.getByRole('button', { name: 'Lisävalinnat' });
  if (toggle.getAttribute('aria-expanded') !== 'true') {
    await user.click(toggle);
  }
}

// Example distances between the test places, as a place book of the preview gives them.
const testDistances: Record<string, string> = {
  'Koti|Testiasiakas': '5.20',
  'Testiasiakas|Koti': '5.40',
  'Koti|Testikauppa': '4.00',
  'Testikauppa|Testiasiakas': '1.60',
  'Toinen testiasiakas|Testikauppa': '2.30',
  'Koti|Hilman lähikauppa': '3.30',
  'Hilman lähikauppa|Koti': '3.30',
};

function createPlaceBook(names: string[]): PlaceBook {
  return {
    isPreview: true,
    loadPlaces: vi.fn().mockResolvedValue(names),
    addPlace: vi.fn().mockResolvedValue(undefined),
    distanceKm(from: string, to: string) {
      const distance = testDistances[`${from}|${to}`];
      if (distance) {
        return distance;
      }
      return null;
    },
  };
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

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('travel of the completion', () => {
  it('shows Kirjaa matka checked with the home visit and its total, and sends the trip only on submit', async () => {
    const user = userEvent.setup();
    // The service lists the home visit last; it is still first and chosen by default.
    const gateway = createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([otherRoute, homeRoute]) });
    renderPage(gateway);
    await user.click(await openCompletion(user));

    const trip = screen.getByLabelText('Kirjaa matka');
    expect(trip).toBeVisible();
    expect(trip).toBeChecked();
    await vi.waitFor(() => expect(trip).toHaveAccessibleDescription('10,6 km'));
    expect(routeMenu()).toHaveValue('client:client-7');
    expect(optionTexts(routeMenu())).toEqual(['Kotikäynti', 'Toinen reitti', 'Manuaalinen reitti']);
    expect(gateway.loadClientRoutes).toHaveBeenCalledWith(5);
    // The route is in the main form, never in the closed additional options.
    expect(screen.getByRole('button', { name: 'Lisävalinnat' })).toHaveAttribute('aria-expanded', 'false');
    expect(completionOptions()).not.toContainElement(routeMenu());
    expect(screen.queryByLabelText('Lähtöpaikka')).not.toBeInTheDocument();
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [
        { start_location: 'Koti', destination: 'Testiasiakas', distance_km: '5.20' },
        { start_location: 'Testiasiakas', destination: 'Koti', distance_km: '5.40' },
      ],
    });
    expect(screen.getByRole('status')).toHaveTextContent('Matka kirjattiin: Kotikäynti · 10,6 km.');
  });

  it('hides every route control with one click and saves a home service without a trip', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute]) });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    const trip = screen.getByLabelText('Kirjaa matka');
    await vi.waitFor(() => expect(trip).toHaveAccessibleDescription('10,6 km'));

    await user.click(trip);

    expect(trip).not.toBeChecked();
    expect(trip).not.toHaveAccessibleDescription();
    expect(screen.queryByLabelText('Reitti')).not.toBeInTheDocument();
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledTimes(1);
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Matkaa ei kirjattu.');
  });

  it('chooses the home visit again when Kirjaa matka is checked again', async () => {
    const user = userEvent.setup();
    renderPage(createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute, otherRoute]) }));
    await user.click(await openCompletion(user));
    await vi.waitFor(() => expect(routeMenu()).toHaveValue('client:client-7'));
    await user.selectOptions(routeMenu(), 'client:client-8');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('4,5 km');

    await user.click(screen.getByLabelText('Kirjaa matka'));
    await user.click(screen.getByLabelText('Kirjaa matka'));

    expect(routeMenu()).toHaveValue('client:client-7');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('10,6 km');
  });

  it('keeps the route chosen at planning preselected, with the home visit still first', async () => {
    const user = userEvent.setup();
    const planned = { kind: 'client' as const, routeId: 'client-8', name: 'Toinen reitti', legs: otherRoute.legs };
    const gateway = createGateway({
      loadClientRoutes: vi.fn().mockResolvedValue([homeRoute, otherRoute]),
      loadPlannedRoute: vi.fn().mockResolvedValue(planned),
    });
    renderPage(gateway);
    await user.click(await openCompletion(user));

    await vi.waitFor(() => expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('4,5 km'));
    expect(gateway.loadPlannedRoute).toHaveBeenCalledWith(101);
    expect(routeMenu()).toHaveValue('client:client-8');
    expect(optionTexts(routeMenu())[0]).toBe('Kotikäynti');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [
        { start_location: 'Koti', destination: 'Kauppa', distance_km: '2.00' },
        { start_location: 'Kauppa', destination: 'Koti', distance_km: '2.50' },
      ],
    });
  });

  it('completes without a trip when no route is chosen, and says so after saving', async () => {
    const user = userEvent.setup();
    // As today's backend: saved trips of the client, but no home visit.
    const gateway = createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([otherRoute]) });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await vi.waitFor(() =>
      expect(optionTexts(routeMenu())).toEqual(['Valitse reitti', 'Toinen reitti', 'Manuaalinen reitti']),
    );
    const trip = screen.getByLabelText('Kirjaa matka');
    expect(trip).toBeChecked();
    expect(trip).not.toHaveAccessibleDescription();
    expect(routeMenu()).toHaveValue('');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Matkaa ei kirjattu, koska reittiä ei ollut valittuna.');
  });

  it('turns Kirjaa matka back on and forgets the route when another visit is chosen', async () => {
    const user = userEvent.setup();
    renderPage(createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute, otherRoute]) }));
    await user.click(await openCompletion(user));
    await vi.waitFor(() => expect(routeMenu()).toHaveValue('client:client-7'));
    await user.selectOptions(routeMenu(), 'client:client-8');
    await user.click(screen.getByLabelText('Kirjaa matka'));

    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));

    expect(screen.getByRole('status')).toHaveTextContent('Edellisen käynnin ajettu matka tyhjennettiin.');
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();

    // Back on the first visit, the home visit is chosen again.
    await user.click(screen.getByRole('button', { name: /Testipalvelu Testiasiakas/ }));
    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();
    await vi.waitFor(() => expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('10,6 km'));
  });

  it('turns Kirjaa matka back on when the flow changes between planned and manual', async () => {
    const user = userEvent.setup();
    renderPage(createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute]) }));
    await user.click(await openCompletion(user));
    await user.click(screen.getByLabelText('Kirjaa matka'));
    expect(screen.getByLabelText('Kirjaa matka')).not.toBeChecked();

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));

    expect(screen.getByLabelText('Kirjaa matka')).toBeChecked();
    // No client is chosen yet, so there is no route and no total.
    expect(screen.getByLabelText('Kirjaa matka')).not.toHaveAccessibleDescription();
    expect(routeMenu()).toHaveValue('');
  });

  it('copies a saved route into a manual route whose kilometres can be corrected', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute, otherRoute]) });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await vi.waitFor(() => expect(routeMenu()).toHaveValue('client:client-7'));
    await user.selectOptions(routeMenu(), 'client:client-8');

    await chooseManualRoute(user);

    expect(screen.getByLabelText('Lähtöpaikka')).toHaveValue('Koti');
    expect(screen.getByLabelText('Määränpää')).toHaveValue('Kauppa');
    expect(screen.getByLabelText('Paluu lähtöpaikkaan')).toBeChecked();
    const distance = screen.getByLabelText('Osuus 2: kilometrit');
    expect(distance).toHaveValue('2,50');
    await user.clear(distance);
    await user.type(distance, '3');
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('5 km');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('5 km');
    // Without a place book no distance is an example.
    expect(screen.queryByText('Esimerkkietäisyydet, eivät Google Maps -laskelmia.')).not.toBeInTheDocument();

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [
        { start_location: 'Koti', destination: 'Kauppa', distance_km: '2.00' },
        { start_location: 'Kauppa', destination: 'Koti', distance_km: '3.00' },
      ],
    });
    expect(otherRoute.legs[1].distanceKm).toBe('2.50');
    expect(screen.getByRole('status')).toHaveTextContent('Matka kirjattiin: Toinen reitti · 5 km.');
  });

  it('warns about an own route of several clients and about a route already recorded that day', async () => {
    const user = userEvent.setup();
    const sameDay = { ...plannedVisits[1], id: 103, plannedDate: '2026-12-07' };
    const gateway = createGateway({
      loadOwnRoutes: vi.fn().mockResolvedValue([sharedRoute]),
      loadPlannedVisits: vi.fn().mockResolvedValue([plannedVisits[0], sameDay]),
    });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await vi.waitFor(() => expect(optionTexts(routeMenu())).toContain('Yhteinen kierros'));
    await user.selectOptions(routeMenu(), 'own:own-3');

    expect(screen.getByText('Reitti kattaa useamman asiakkaan. Kirjaa kilometrit vain yhdelle käynnille.')).toBeInTheDocument();
    const recordedText = 'Tämä reitti on jo kirjattu tälle päivälle tämän istunnon aikana. Kirjaa se vain kerran.';
    expect(screen.queryByText(recordedText)).not.toBeInTheDocument();
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'Merkitse toinen käynti' }));
    await user.click(await screen.findByRole('button', { name: /Toinen testiasiakas/ }));
    await vi.waitFor(() => expect(optionTexts(routeMenu())).toContain('Yhteinen kierros'));
    await user.selectOptions(routeMenu(), 'own:own-3');
    expect(screen.getByText(recordedText)).toBeInTheDocument();
  });
});

describe('manual route of the completion', () => {
  const areaOptions = {
    clients: [
      { id: 5, name: 'Testiasiakas', travel: { area: 'Testialue' } },
      { id: 6, name: 'Toinen testiasiakas' },
    ],
    services: options.services,
  };

  it('starts at home, offers the saved places by their own names and updates the example kilometres', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ places: createPlaceBook(['Testikauppa']) });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);

    expect(screen.getByLabelText('Lähtöpaikka')).toHaveValue('Koti');
    const destination = screen.getByLabelText('Määränpää');
    expect(optionTexts(destination)).toEqual([
      'Valitse',
      'Koti',
      'Testiasiakas',
      'Toinen testiasiakas',
      'Testikauppa',
      'Lisää uusi kohde…',
    ]);
    expect(screen.queryByLabelText('Osuus 1: kilometrit')).not.toBeInTheDocument();

    await user.selectOptions(destination, 'Testiasiakas');
    expect(screen.getByLabelText('Osuus 1: kilometrit')).toHaveValue('5,20');
    expect(screen.getByLabelText('Osuus 2: kilometrit')).toHaveValue('5,40');
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('10,6 km');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('10,6 km');
    expect(screen.getByText('Esimerkkietäisyydet, eivät Google Maps -laskelmia.')).toBeInTheDocument();

    // A stop, the return and the start each change the kilometres at once.
    await user.click(screen.getByRole('button', { name: 'Lisää välikohde' }));
    await user.selectOptions(screen.getByLabelText('Välikohde 1'), 'Testikauppa');
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('11 km');
    await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('5,6 km');
    expect(screen.queryByLabelText('Osuus 3: kilometrit')).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Lähtöpaikka'), 'Toinen testiasiakas');
    expect(screen.getByLabelText('Osuus 1: kilometrit')).toHaveValue('2,30');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('3,9 km');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [
        { start_location: 'Toinen testiasiakas', destination: 'Testikauppa', distance_km: '2.30' },
        { start_location: 'Testikauppa', destination: 'Testiasiakas', distance_km: '1.60' },
      ],
    });
    expect(screen.getByRole('status')).toHaveTextContent(
      'Matka kirjattiin: Toinen testiasiakas → Testikauppa → Testiasiakas · 3,9 km.',
    );
  });

  it('adds a place found by the search under a name of the user own', async () => {
    const user = userEvent.setup();
    const found = { id: 'p1', name: 'S-market Testilä', address: 'Testikatu 1' };
    const search = vi.fn().mockResolvedValue([found]);
    const places = createPlaceBook([]);
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(areaOptions),
      errandSearch: { isPreview: true, search },
      places,
    });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);

    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Lisää uusi kohde…');

    expect(screen.getByText('Esikatselu: esimerkkitulokset. Google Maps ei ole vielä käytössä.')).toBeInTheDocument();
    expect(screen.getByLabelText('Asiointikohde')).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Hae' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Kirjoita hakusana, esimerkiksi apteekki.');
    expect(search).not.toHaveBeenCalled();

    // Enter searches; it never saves the visit. Only the text and the area are sent.
    await user.type(screen.getByLabelText('Asiointikohde'), 'kauppa{Enter}');
    expect(search).toHaveBeenCalledWith({ text: 'kauppa', area: 'Testialue' });
    expect(JSON.stringify(search.mock.calls)).not.toContain('Testiasiakas');
    expect(gateway.completeVisit).not.toHaveBeenCalled();

    await user.click(await screen.findByRole('button', { name: 'S-market Testilä Testikatu 1' }));
    const name = screen.getByLabelText('Oma nimi kohteelle');
    expect(name).toHaveValue('S-market Testilä');
    await user.clear(name);
    await user.type(name, 'Hilman lähikauppa{Enter}');

    expect(places.addPlace).toHaveBeenCalledWith(found, 'Hilman lähikauppa');
    expect(screen.queryByLabelText('Oma nimi kohteelle')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Määränpää')).toHaveValue('Hilman lähikauppa');
    expect(optionTexts(screen.getByLabelText('Lähtöpaikka'))).toContain('Hilman lähikauppa');
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('6,6 km');
    expect(gateway.completeVisit).not.toHaveBeenCalled();
  });

  it('names a place for the session only and invents no kilometres without a place book', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);

    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Lisää uusi kohde…');
    expect(screen.queryByLabelText('Asiointikohde')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Lisää kohde' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Anna kohteelle nimi.');
    await user.type(screen.getByLabelText('Oma nimi kohteelle'), 'Kauppa');
    await user.click(screen.getByRole('button', { name: 'Lisää kohde' }));

    expect(screen.getByLabelText('Määränpää')).toHaveValue('Kauppa');
    expect(screen.getByLabelText('Osuus 1: kilometrit')).toHaveValue('');
    expect(screen.queryByText('Esimerkkietäisyydet, eivät Google Maps -laskelmia.')).not.toBeInTheDocument();
    await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
    await user.type(screen.getByLabelText('Osuus 1: kilometrit'), '4,8');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [{ start_location: 'Koti', destination: 'Kauppa', distance_km: '4.80' }],
    });
  });

  it('asks for every place a manual route shows before saving', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);
    await user.click(screen.getByRole('button', { name: 'Lisää välikohde' }));
    expect(screen.getByLabelText('Välikohde 1')).toHaveFocus();
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Testiasiakas');

    await user.click(completeButton());

    expect(screen.getByLabelText('Välikohde 1')).toHaveAccessibleDescription('Valitse välikohde.');
    expect(screen.getByLabelText('Välikohde 1')).toHaveFocus();
    expect(gateway.completeVisit).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'Poista välikohde 1' }));
    expect(screen.queryByLabelText('Välikohde 1')).not.toBeInTheDocument();
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(101, {
      legs: [
        { start_location: 'Koti', destination: 'Testiasiakas', distance_km: null },
        { start_location: 'Testiasiakas', destination: 'Koti', distance_km: null },
      ],
    });
  });
});

describe('additional options of the completion', () => {
  it('has the receipts in both flows, the extra costs only by hand, and no route controls', async () => {
    const user = userEvent.setup();
    renderPage(createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([homeRoute]) }), createReceiptGateway());
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);
    await openOptions(user);

    const panel = within(completionOptions());
    expect(panel.getByRole('button', { name: 'Lisää kuitti' })).toBeVisible();
    expect(panel.queryByLabelText('Lisäkulu 1: summa euroina')).not.toBeInTheDocument();
    expect(panel.queryByLabelText('Kirjaa matka')).not.toBeInTheDocument();
    expect(panel.queryByLabelText('Reitti')).not.toBeInTheDocument();
    expect(panel.queryByLabelText('Lähtöpaikka')).not.toBeInTheDocument();
    expect(panel.queryByText('Matkan reitti')).not.toBeInTheDocument();

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));

    const manualPanel = within(completionOptions());
    expect(manualPanel.getByRole('button', { name: 'Lisää kuitti' })).toBeVisible();
    expect(manualPanel.getByLabelText('Lisäkulu 1: summa euroina')).toBeVisible();
    expect(manualPanel.queryByLabelText('Reitti')).not.toBeInTheDocument();
    expect(manualPanel.queryByLabelText('Kirjaa matka')).not.toBeInTheDocument();
  });

  it('forgets the receipts when the flow changes and saves those of a visit by hand after it', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue({
        clients: [
          { id: 5, name: 'Testiasiakas', defaultServiceId: 1 },
          { id: 6, name: 'Toinen testiasiakas' },
        ],
        services: options.services,
      }),
    });
    const receiptGateway = createReceiptGateway();
    renderPage(gateway, receiptGateway);
    await user.click(await openCompletion(user));
    await openOptions(user);
    await addVisitReceipt(user, '3,00');
    expect(screen.getByRole('list', { name: 'Käynnin kuitit' })).toHaveTextContent('3,00');

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.queryByRole('list', { name: 'Käynnin kuitit' })).not.toBeInTheDocument();
    await addVisitReceipt(user, '8,10');
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    await typeTime(user, 'Alkamisaika', '0900');
    await typeTime(user, 'Päättymisaika', '1000');
    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(vi.mocked(gateway.createCompletedVisit).mock.calls)).not.toContain('8.10');
    const created = await vi.mocked(gateway.createCompletedVisit).mock.results[0].value;
    expect(receiptGateway.createReceipt).toHaveBeenCalledTimes(1);
    expect(vi.mocked(receiptGateway.createReceipt).mock.calls[0][1]).toMatchObject({ amount: '8.10', visit_id: created.id });
    expect(screen.getByRole('status')).toHaveTextContent('Kuitti tallennettu.');
  });
});

describe('fixed completion defects', () => {
  it('locks the form while saving and retries the trip that was sent for the saved visit', async () => {
    const user = userEvent.setup();
    let finish = () => {};
    const completeVisit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    const saveVisitTrip = vi.fn().mockRejectedValueOnce(new VisitGatewayError('unavailable')).mockResolvedValue(undefined);
    const gateway = createGateway({ completeVisit, saveVisitTrip });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await chooseManualRoute(user);
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Toinen testiasiakas');
    await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
    await user.type(screen.getByLabelText('Osuus 1: kilometrit'), '4,8');

    await user.click(completeButton());

    // Nothing can be changed while the visit is being saved.
    expect(screen.getByLabelText('Määränpää')).toBeDisabled();
    expect(screen.getByRole('button', { name: /Toinen testiasiakas/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Määränpää'), { target: { value: 'Testiasiakas' } });
    fireEvent.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));
    expect(screen.getByLabelText('Määränpää')).toHaveValue('Toinen testiasiakas');

    await act(async () => {
      finish();
    });

    expect(await screen.findByRole('alert')).toHaveTextContent('Käynti on merkitty toteutuneeksi, mutta ajettua matkaa ei tallennettu.');
    // The retry shows a copy of the trip that was sent.
    expect(screen.getByLabelText('Osuus 1: määränpää')).toHaveValue('Toinen testiasiakas');
    await user.click(screen.getByRole('button', { name: 'Yritä tallentaa matka uudelleen' }));
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(completeVisit).toHaveBeenCalledTimes(1);
    expect(saveVisitTrip).toHaveBeenLastCalledWith(101, {
      legs: [{ start_location: 'Koti', destination: 'Toinen testiasiakas', distance_km: '4.80' }],
    });
  });

  it('keeps edited times when the chosen visit is chosen again', async () => {
    const user = userEvent.setup();
    renderPage(createGateway());
    const card = await openCompletion(user);
    await user.click(card);
    await typeTime(user, 'Alkamisaika', '1300');
    await typeTime(user, 'Päättymisaika', '1415');

    await user.click(card);

    expect(screen.getByRole('button', { name: /Alkamisaika/ })).toHaveTextContent('13:00');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('14:15');
  });

  it('uses the plan of the chosen visit while the list loads again or has failed', async () => {
    const user = userEvent.setup();
    const loadPlannedVisits = vi
      .fn()
      .mockResolvedValueOnce(plannedVisits)
      .mockReturnValueOnce(new Promise(() => {}))
      .mockRejectedValueOnce(new VisitGatewayError('unavailable'));
    renderPage(createGateway({ loadPlannedVisits }));
    await user.click(await openCompletion(user));

    // Coming back loads the list again; it is still loading.
    await chooseMode(user, 'Pikamerkintä');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    expect(screen.queryByRole('button', { name: /Testipalvelu Testiasiakas/ })).not.toBeInTheDocument();
    await typeTime(user, 'Alkamisaika', '1000');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('11:00');

    // The next load fails.
    await chooseMode(user, 'Pikamerkintä');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    expect(await screen.findByRole('alert')).toHaveTextContent('Palvelu ei ole juuri nyt käytettävissä.');
    await typeTime(user, 'Alkamisaika', '0900');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('10:00');
  });

  it('forgets a receipt error when another visit is chosen', async () => {
    const user = userEvent.setup();
    renderPage(createGateway(), createReceiptGateway({ protectedFieldsEnabled: true }));
    await user.click(await openCompletion(user));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Lisää kuitti' }));
    const tooLarge = new File(['x'], 'iso.jpg', { type: 'image/jpeg' });
    Object.defineProperty(tooLarge, 'size', { value: 10 * 1024 * 1024 + 1 });
    await user.upload(screen.getByLabelText('Kuvaa kuitti'), tooLarge);
    expect(screen.getByRole('alert')).toHaveTextContent('Tiedosto on liian suuri.');

    await user.click(screen.getByRole('button', { name: /Toinen testiasiakas/ }));

    expect(screen.queryByText('Tiedosto on liian suuri.')).not.toBeInTheDocument();
  });

  it('brings the quick entry save button back into view when a notice appears above it', async () => {
    const user = userEvent.setup();
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, 'scrollIntoView', { configurable: true, value: scrollIntoView });
    try {
      renderPage(createGateway());
      await fillPlan(user);
      await chooseMode(user, 'Laajanäkymä');
      await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
      await user.selectOptions(screen.getByLabelText('Kiireellisyys'), '1');
      await chooseMode(user, 'Pikamerkintä');
      scrollIntoView.mockClear();

      await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

      expect(screen.getByRole('status')).toHaveTextContent('Laajanäkymän tiedot');
      expect(scrollIntoView).toHaveBeenCalledWith({ block: 'nearest' });
      expect(scrollIntoView.mock.contexts[0]).toHaveClass('action-bar');
    } finally {
      delete (HTMLElement.prototype as Partial<HTMLElement>).scrollIntoView;
    }
  });
});

describe('completion filled by hand', () => {
  const manualOptions = {
    clients: [
      { id: 5, name: 'Testiasiakas', defaultServiceId: 1 },
      { id: 6, name: 'Toinen testiasiakas' },
    ],
    services: [
      { id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00', defaultDurationMinutes: 45 },
      { id: 2, name: 'Toinen palvelu', defaultHourlyRate: '40.00' },
    ],
  };

  async function openManual(user: User) {
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    const toggle = screen.getByLabelText('Täytä manuaalisesti');
    expect(toggle).not.toBeChecked();
    await user.click(toggle);
  }

  it('fills the defaults of the client and saves the visit as completed without a distance', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(manualOptions),
      loadPlannedVisits: vi.fn().mockResolvedValue([]),
    });
    renderPage(gateway);
    await openManual(user);

    expect(screen.getByLabelText('Päivämäärä')).toHaveValue('2026-12-08');
    expect(screen.getByLabelText('Päivämäärä')).toHaveAttribute('max', '2026-12-08');
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    expect(screen.getByLabelText('Palvelu')).toHaveValue('1');
    expect(screen.getByLabelText('Hinta €/h')).toHaveValue('32,00');
    await typeTime(user, 'Alkamisaika', '1000');
    expect(screen.getByRole('button', { name: /Päättymisaika/ })).toHaveTextContent('10:45');
    expect(screen.getByText('Kesto').parentElement).toHaveTextContent('Kesto 45 min');

    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    expect(screen.getByText('Lisäkuluja ei vielä tallenneta.')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Lisäkulu 1: summa euroina'), '5,50');
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Käsin kirjattu');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledWith({
      client_id: 5,
      service_id: 1,
      started_at: '2026-12-08T08:00:00.000Z',
      ended_at: '2026-12-08T08:45:00.000Z',
      price: '32.00',
      note: 'Käsin kirjattu',
    });
    expect(JSON.stringify(vi.mocked(gateway.createCompletedVisit).mock.calls)).not.toContain('5,50');
    expect(gateway.completeVisit).not.toHaveBeenCalled();
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Lisäkuluja ei tallennettu');
    // The client has no route, so nothing was recorded and the confirmation says so.
    expect(screen.getByRole('status')).toHaveTextContent('Matkaa ei kirjattu, koska reittiä ei ollut valittuna.');
  });

  it('blocks a future day and warns once about a planned visit of the same client and day', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await openManual(user);
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    await user.selectOptions(screen.getByLabelText('Palvelu'), '1');
    fireEvent.change(screen.getByLabelText('Päivämäärä'), { target: { value: '2026-12-09' } });
    await typeTime(user, 'Alkamisaika', '1000');
    await typeTime(user, 'Päättymisaika', '1100');

    await user.click(completeButton());
    expect(screen.getByText('Päivä ei voi olla tulevaisuudessa.')).toBeInTheDocument();
    expect(gateway.createCompletedVisit).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Päivämäärä'), { target: { value: '2026-12-07' } });
    await user.click(completeButton());
    expect(screen.getByText(/Asiakkaalla on tälle päivälle suunniteltu käynti/)).toBeInTheDocument();
    expect(gateway.createCompletedVisit).not.toHaveBeenCalled();

    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledTimes(1);
    expect(gateway.createCompletedVisit).toHaveBeenCalledWith({
      client_id: 5,
      service_id: 1,
      started_at: '2026-12-07T08:00:00.000Z',
      ended_at: '2026-12-07T09:00:00.000Z',
      price: '32.00',
    });
  });

  it('saves a confirmed trip of a hand-filled visit after the visit, for the new visit', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(manualOptions),
      loadPlannedVisits: vi.fn().mockResolvedValue([]),
      createCompletedVisit: vi.fn(async () => {
        calls.push('visit');
        return { id: 900 };
      }),
      saveVisitTrip: vi.fn(async () => {
        calls.push('trip');
      }),
    });
    renderPage(gateway);
    await openManual(user);
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    await typeTime(user, 'Alkamisaika', '0900');
    await chooseManualRoute(user);
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Toinen testiasiakas');
    await user.click(screen.getByLabelText('Paluu lähtöpaikkaan'));
    await user.type(screen.getByLabelText('Osuus 1: kilometrit'), '4,8');

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(calls).toEqual(['visit', 'trip']);
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(900, {
      legs: [{ start_location: 'Koti', destination: 'Toinen testiasiakas', distance_km: '4.80' }],
    });
  });

  it('never sends the note of a chosen planned visit with a visit filled by hand', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadOptions: vi.fn().mockResolvedValue(manualOptions) });
    renderPage(gateway);
    await user.click(await openCompletion(user));
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Testiasiakkaan käynti');

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Asiakas'), '6');
    await user.selectOptions(screen.getByLabelText('Palvelu'), '2');
    await typeTime(user, 'Alkamisaika', '0900');
    await typeTime(user, 'Päättymisaika', '1000');
    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledWith({
      client_id: 6,
      service_id: 2,
      started_at: '2026-12-08T07:00:00.000Z',
      ended_at: '2026-12-08T08:00:00.000Z',
      price: '40.00',
    });
    expect(JSON.stringify(vi.mocked(gateway.createCompletedVisit).mock.calls)).not.toContain('Testiasiakkaan käynti');
    expect(gateway.completeVisit).not.toHaveBeenCalled();
  });

  it('empties the note and the receipt of the previous client when the client changes, and says so', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(manualOptions),
      loadPlannedVisits: vi.fn().mockResolvedValue([]),
    });
    const receiptGateway = createReceiptGateway();
    renderPage(gateway, receiptGateway);
    await openManual(user);
    // A note written before any client is chosen stays with the first client, without a notice.
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Kirjoitettu ensin');
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('Kirjoitettu ensin');
    expect(screen.queryByText(/tyhjennettiin/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await addVisitReceipt(user, '2,00');
    expect(screen.getByRole('list', { name: 'Käynnin kuitit' })).toHaveTextContent('2,00');
    await user.selectOptions(screen.getByLabelText('Asiakas'), '6');
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    expect(screen.queryByRole('list', { name: 'Käynnin kuitit' })).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Edellisen käynnin muistiinpano ja kuitti tyhjennettiin.');

    await user.selectOptions(screen.getByLabelText('Palvelu'), '2');
    await typeTime(user, 'Alkamisaika', '0900');
    await typeTime(user, 'Päättymisaika', '1000');
    await user.click(completeButton());
    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledWith({
      client_id: 6,
      service_id: 2,
      started_at: '2026-12-08T07:00:00.000Z',
      ended_at: '2026-12-08T08:00:00.000Z',
      price: '40.00',
    });
    expect(JSON.stringify(vi.mocked(gateway.createCompletedVisit).mock.calls)).not.toContain('Kirjoitettu ensin');
    // The receipt of the previous client was never sent
    expect(receiptGateway.createReceipt).not.toHaveBeenCalled();
  });

  it('says so when Täytä manuaalisesti empties a note', async () => {
    const user = userEvent.setup();
    renderPage(createGateway({ loadOptions: vi.fn().mockResolvedValue(manualOptions) }));
    await user.click(await openCompletion(user));
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Testiasiakkaan käynti');

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    expect(screen.getByRole('status')).toHaveTextContent('Edellisen käynnin muistiinpano tyhjennettiin.');

    // Back to the list: the note written by hand is emptied and told as well.
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Käsin kirjattu');
    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    expect(screen.getByRole('status')).toHaveTextContent('Edellisen käynnin muistiinpano tyhjennettiin.');
  });

  it('never sends the note of a visit filled by hand with a chosen planned visit', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadOptions: vi.fn().mockResolvedValue(manualOptions) });
    renderPage(gateway);
    await openManual(user);
    await user.selectOptions(screen.getByLabelText('Asiakas'), '6');
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Toisen asiakkaan käynti');

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    await user.click(await screen.findByRole('button', { name: /Testipalvelu Testiasiakas/ }));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.completeVisit).toHaveBeenCalledWith(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:00:00.000Z',
    });
    expect(gateway.createCompletedVisit).not.toHaveBeenCalled();
  });

  it('keeps a note written before any visit or client was chosen when the mode changes', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadOptions: vi.fn().mockResolvedValue(manualOptions) });
    renderPage(gateway);
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    await user.type(screen.getByLabelText('Muistiinpanot'), 'Ennen valintaa');

    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('Ennen valintaa');
    // Written or kept in the mode filled by hand, it belongs to that visit.
    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    expect(screen.getByLabelText('Muistiinpanot')).toHaveValue('');
  });
});

describe('travel of a completion filled by hand', () => {
  const manualOptions = {
    clients: [{ id: 5, name: 'Testiasiakas', defaultServiceId: 1 }],
    services: [{ id: 1, name: 'Testipalvelu', defaultHourlyRate: '32.00', defaultDurationMinutes: 45 }],
  };

  async function fillManualVisit(user: User) {
    await screen.findByLabelText('Asiakas');
    await chooseMode(user, 'Merkitse toteutuneeksi');
    await user.click(screen.getByLabelText('Täytä manuaalisesti'));
    await user.selectOptions(screen.getByLabelText('Asiakas'), '5');
    await typeTime(user, 'Alkamisaika', '0900');
  }

  it('records the home visit of the client for the new visit by default', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(manualOptions),
      loadPlannedVisits: vi.fn().mockResolvedValue([]),
      loadClientRoutes: vi.fn().mockResolvedValue([homeRoute]),
    });
    renderPage(gateway);
    await fillManualVisit(user);
    await vi.waitFor(() => expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('10,6 km'));

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledTimes(1);
    expect(gateway.saveVisitTrip).toHaveBeenCalledWith(900, {
      legs: [
        { start_location: 'Koti', destination: 'Testiasiakas', distance_km: '5.20' },
        { start_location: 'Testiasiakas', destination: 'Koti', distance_km: '5.40' },
      ],
    });
  });

  it('records a home service with Kirjaa matka turned off without any trip', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      loadOptions: vi.fn().mockResolvedValue(manualOptions),
      loadPlannedVisits: vi.fn().mockResolvedValue([]),
      loadClientRoutes: vi.fn().mockResolvedValue([homeRoute]),
    });
    renderPage(gateway);
    await fillManualVisit(user);
    await user.click(screen.getByLabelText('Kirjaa matka'));

    await user.click(completeButton());

    await screen.findByRole('heading', { name: 'Käynti merkitty toteutuneeksi' });
    expect(gateway.createCompletedVisit).toHaveBeenCalledTimes(1);
    expect(gateway.saveVisitTrip).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('Matkaa ei kirjattu.');
  });
});

describe('travel of the detailed view', () => {
  async function openDetailed(user: User) {
    await fillPlan(user);
    await chooseMode(user, 'Laajanäkymä');
  }

  function detailedOptions() {
    return document.getElementById('visit-options-panel') as HTMLElement;
  }

  it('shows Kirjaa matka checked with the home visit outside Lisävalinnat and removes travel with one click', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({ loadClientRoutes: vi.fn().mockResolvedValue([otherRoute, homeRoute]) });
    renderPage(gateway);
    await openDetailed(user);

    const trip = screen.getByLabelText('Kirjaa matka');
    expect(trip).toBeChecked();
    await vi.waitFor(() => expect(trip).toHaveAccessibleDescription('10,6 km'));
    expect(routeMenu()).toHaveValue('client:client-7');
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.selectOptions(screen.getByLabelText('Kiireellisyys'), '1');
    const panel = within(detailedOptions());
    expect(panel.getByLabelText('Työn kuvaus')).toBeVisible();
    expect(panel.queryByLabelText('Reitti')).not.toBeInTheDocument();
    expect(panel.queryByLabelText('Kirjaa matka')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Lisävalinnat' })).toHaveTextContent(/^Lisävalinnat$/);

    await user.selectOptions(routeMenu(), 'client:client-8');
    await user.click(trip);
    expect(screen.queryByLabelText('Reitti')).not.toBeInTheDocument();
    expect(trip).not.toHaveAccessibleDescription();
    // Checked again, the home visit is chosen.
    await user.click(trip);
    expect(routeMenu()).toHaveValue('client:client-7');
    await user.click(trip);

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));
    await screen.findByRole('heading', { name: 'Käynti tallennettu' });
    expect(gateway.createPlannedVisit).toHaveBeenCalledTimes(1);
    expect(gateway.rememberPlannedRoute).not.toHaveBeenCalled();
  });

  it('keeps a place being added and an open time choice when the screen turns between the layouts', async () => {
    // A layout that can change during the test, as when a tablet is turned.
    const layout = { compact: false };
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

    const user = userEvent.setup();
    renderPage(createGateway({ places: createPlaceBook(['Testikauppa']) }));
    await openDetailed(user);
    await chooseManualRoute(user);
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Lisää uusi kohde…');
    expect(screen.getByRole('group', { name: 'Lisää uusi kohde' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Päättymisaika/ }));
    const endPanel = document.getElementById('visit-times-panel') as HTMLElement;
    await user.click(within(endPanel).getByRole('button', { name: '10:00' }));
    expect(screen.getByRole('group', { name: 'Päättymisaika: valitse minuutit' })).toBeInTheDocument();

    // Kesto and Tulos stay in the time section on both layouts: the same element, never remounted.
    const summary = screen.getByText('Kesto').closest('.visit-summary');
    expect(summary?.closest('.form-section--time')).not.toBeNull();

    turnScreen(true);
    expect(screen.getByRole('group', { name: 'Lisää uusi kohde' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Päättymisaika: valitse minuutit' })).toBeInTheDocument();
    expect(screen.getByText('Kesto').closest('.visit-summary')).toBe(summary);

    turnScreen(false);
    expect(screen.getByRole('group', { name: 'Lisää uusi kohde' })).toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Päättymisaika: valitse minuutit' })).toBeInTheDocument();
    expect(screen.getByText('Kesto').closest('.visit-summary')).toBe(summary);
    expect(summary?.closest('.visit-plan__summary')).toBeNull();
  });

  it('remembers a manual route with places of the user own names for the completion', async () => {
    const user = userEvent.setup();
    const gateway = createGateway({
      places: createPlaceBook(['Hilman lähikauppa']),
      rememberPlannedRoute: vi.fn().mockResolvedValue(true),
    });
    renderPage(gateway);
    await openDetailed(user);
    await chooseManualRoute(user);

    expect(screen.getByLabelText('Lähtöpaikka')).toHaveValue('Koti');
    await user.selectOptions(screen.getByLabelText('Määränpää'), 'Hilman lähikauppa');
    expect(screen.getByText('Yhteensä').parentElement).toHaveTextContent('6,6 km');
    expect(screen.getByLabelText('Kirjaa matka')).toHaveAccessibleDescription('6,6 km');
    const saveRoute = screen.getByLabelText('Tallenna vakioreitiksi');
    expect(saveRoute).toBeDisabled();
    expect(saveRoute).not.toBeChecked();

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    await screen.findByRole('heading', { name: 'Käynti tallennettu' });
    expect(JSON.stringify(vi.mocked(gateway.createPlannedVisit).mock.calls)).not.toContain('Hilman');
    expect(gateway.rememberPlannedRoute).toHaveBeenCalledWith(1, {
      kind: 'manual',
      routeId: '',
      name: '',
      legs: [
        { from: 'Koti', to: 'Hilman lähikauppa', distanceKm: '3.30' },
        { from: 'Hilman lähikauppa', to: 'Koti', distanceKm: '3.30' },
      ],
    });
    expect(screen.getByRole('status')).toHaveTextContent('Esikatselu ehdottaa valittua reittiä');
  });

  it('asks for the places of a manual route before saving the plan', async () => {
    const user = userEvent.setup();
    const gateway = createGateway();
    renderPage(gateway);
    await openDetailed(user);
    await chooseManualRoute(user);
    await user.click(screen.getByRole('button', { name: 'Lisää välikohde' }));
    await user.selectOptions(screen.getByLabelText('Välikohde 1'), 'Toinen testiasiakas');
    // The start time panel of the detailed view is open from the start.
    await user.type(screen.getByLabelText('Kirjoita aika: Alkamisaika'), '0900');
    await typeTime(user, 'Päättymisaika', '1000');

    await user.click(screen.getByRole('button', { name: 'Tallenna käynti' }));

    expect(screen.getByLabelText('Määränpää')).toHaveAccessibleDescription('Valitse määränpää.');
    expect(screen.getByLabelText('Määränpää')).toHaveFocus();
    expect(gateway.createPlannedVisit).not.toHaveBeenCalled();
  });
});
