import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';
import {
  previewClientGateway,
  previewRouteGateway,
  previewVisitCalendarGateway,
  previewVisitGateway,
} from '../../src/mocks/visitFixtures';
import type { SavedRoute } from '../../src/types/visit';

// The preview data is one in-memory store shared by the tests of this file, so every test uses
// names of its own.

afterEach(() => vi.unstubAllGlobals());

function stubCompact() {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('max-width: 1023px'),
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

/** A screen whose width can be changed during a test: compact below 1024 px, wide otherwise. */
function stubSwitchableMedia(startCompact: boolean): (compact: boolean) => void {
  let compact = startCompact;
  const listeners = new Set<() => void>();
  vi.stubGlobal('matchMedia', (query: string) => ({
    get matches() {
      if (query.includes('max-width: 1023px')) {
        return compact;
      }
      return !compact;
    },
    addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
  }));
  return (next: boolean) => {
    compact = next;
    act(() => {
      for (const listener of listeners) {
        listener();
      }
    });
  };
}

function renderRoute(route: string) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

function names(routes: SavedRoute[]): string[] {
  const found: string[] = [];
  for (const route of routes) {
    found.push(route.name);
  }
  return found;
}

async function choose(label: string, text: string, option: string | RegExp) {
  const user = userEvent.setup();
  const field = screen.getByRole('combobox', { name: label });
  await user.click(field);
  await user.type(field, text);
  await user.click(within(screen.getByRole('listbox', { name: label })).getByRole('option', { name: option }));
}

describe('the shared route store', () => {
  it('gives every client the home visit first and never deletes or renames it', async () => {
    const data = await previewRouteGateway.load();
    for (const client of data.clients) {
      const own: SavedRoute[] = [];
      for (const route of data.clientRoutes) {
        if (route.clientId === client.id && route.isDefault) {
          own.push(route);
        }
      }
      expect(names(own), client.name).toEqual(['Kotikäynti']);
    }
    const hilma = await previewVisitGateway.loadClientRoutes(6);
    expect(names(hilma)).toEqual(['Kotikäynti', 'Hilman lähikauppa', 'Hilman apteekkikäynti', 'Hilman pankkiasiointi']);

    await expect(previewRouteGateway.deleteRoute('client-5')).rejects.toThrow();
    await previewRouteGateway.updateRoute('client-5', {
      kind: 'client',
      clientId: 1,
      name: 'Uusi nimi',
      description: '',
      legs: [
        { from: 'Muualta', to: 'Hilma Esimerkki', distanceKm: '4.80' },
        { from: 'Hilma Esimerkki', to: 'Muualle', distanceKm: '4.90' },
      ],
    });
    const after = await previewVisitGateway.loadClientRoutes(6);
    expect(after[0]).toMatchObject({ id: 'client-5', name: 'Kotikäynti', isDefault: true, clientId: 6 });
    expect(after[0].legs).toEqual([
      { from: 'Koti', to: 'Hilma Esimerkki', distanceKm: '4.80', minutes: 8 },
      { from: 'Hilma Esimerkki', to: 'Koti', distanceKm: '4.90', minutes: 8 },
    ]);
  });

  it('adds the home visit for a client added later', async () => {
    const created = await previewClientGateway.createClient({
      first_name: 'Reittitesti',
      last_name: 'Asiakas',
      phone: null,
      email: null,
      street_address: null,
      postal_code: null,
      city: null,
    });
    const routes = await previewVisitGateway.loadClientRoutes(created.id);
    expect(routes).toHaveLength(1);
    expect(routes[0]).toMatchObject({ name: 'Kotikäynti', isDefault: true });
    expect(routes[0].legs.map((leg) => `${leg.from}>${leg.to}`)).toEqual(['Koti>Reittitesti Asiakas', 'Reittitesti Asiakas>Koti']);
  });

  it('shows new client routes and places at once in the visit views and the client details', async () => {
    const created = await previewRouteGateway.createRoute({
      kind: 'client',
      clientId: 2,
      name: 'Kaupan kautta',
      description: '',
      legs: [
        { from: 'Koti', to: 'Esimerkkiasiakas 2', distanceKm: '8.10' },
        { from: 'Esimerkkiasiakas 2', to: 'Koti', distanceKm: '8.30' },
      ],
    });
    const visitRoutes = await previewVisitGateway.loadClientRoutes(2);
    expect(names(visitRoutes)).toEqual(['Kotikäynti', 'Kaupan kautta']);
    expect(names(await previewClientGateway.loadClientRoutes(2))).toContain('Kaupan kautta');

    const own = await previewRouteGateway.createRoute({
      kind: 'own',
      clientId: null,
      name: 'Kierros kakkoselle',
      description: '',
      legs: [{ from: 'Koti', to: 'Esimerkkiasiakas 2', distanceKm: null }],
    });
    expect(names((await previewVisitGateway.loadOwnRoutes()) ?? [])).toContain('Kierros kakkoselle');
    expect(names(await previewClientGateway.loadClientRoutes(2))).toContain('Kierros kakkoselle');

    await previewRouteGateway.createPlace({
      alias: 'Testikirjasto',
      officialName: 'Esimerkkikirjasto',
      address: 'Kirjastonkatu 3, Esimerkkilä',
      clientId: 2,
      found: { id: 'place-3', name: 'Esimerkkikirjasto', address: 'Kirjastonkatu 3, Esimerkkilä' },
    });
    const book = previewVisitGateway.places;
    expect(book).not.toBeNull();
    expect(await book?.loadPlaces()).toContain('Testikirjasto');
    expect(book?.distanceKm('Koti', 'Testikirjasto')).toBe('7.60');

    await previewRouteGateway.deleteRoute(created.id);
    await previewRouteGateway.deleteRoute(own.id);
    expect(names(await previewVisitGateway.loadClientRoutes(2))).toEqual(['Kotikäynti']);
  });

  it('keeps the saved trip of a completed visit when its route or place is changed or deleted', async () => {
    const template = (await previewVisitGateway.loadClientRoutes(1))[2];
    expect(template.name).toBe('Hilman apteekkikäynti');
    await previewVisitGateway.completeVisit(101, {
      started_at: '2026-12-07T12:00:00.000Z',
      ended_at: '2026-12-07T13:00:00.000Z',
    });
    const legs = [];
    for (const leg of template.legs) {
      legs.push({ start_location: leg.from, destination: leg.to, distance_km: leg.distanceKm });
    }
    await previewVisitGateway.saveVisitTrip(101, { legs });
    const plannedBefore = await previewVisitGateway.loadPlannedRoute(101);

    await previewRouteGateway.updateRoute(template.id, {
      kind: 'client',
      clientId: 1,
      name: 'Muutettu apteekkikäynti',
      description: '',
      legs: [{ from: 'Koti', to: 'Muualle', distanceKm: '99.00' }],
    });
    const data = await previewRouteGateway.load();
    for (const place of data.places) {
      if (place.alias === 'Hilman apteekki') {
        await previewRouteGateway.deletePlace(place.id);
      }
    }
    await previewRouteGateway.deleteRoute(template.id);

    const visits = await previewVisitCalendarGateway.loadVisits();
    const completed = visits.find((visit) => visit.id === 101);
    expect(completed).toMatchObject({ status: 'completed', distanceKm: '17.10' });
    expect(await previewVisitGateway.loadPlannedRoute(101)).toEqual(plannedBefore);
    expect(plannedBefore?.legs[1]).toMatchObject({ to: 'Hilman apteekki', distanceKm: '3.10' });
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });
});

describe('Reitit', () => {
  it('has three real tabs, an add button that follows the tab and a search per tab', async () => {
    const user = userEvent.setup();
    renderRoute('/reitit');
    const tabs = await screen.findByRole('tablist', { name: 'Reittien välilehdet' });
    const clientTab = within(tabs).getByRole('tab', { name: 'Asiakasreitit' });
    expect(clientTab).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('button', { name: 'Uusi asiakasreitti' })).toBeInTheDocument();
    const list = screen.getByRole('navigation', { name: 'Asiakkaat ja reitit' });
    expect(within(list).getByRole('link', { name: /Hilma Esimerkki/ })).toHaveTextContent('4 reittiä');
    // The first client is open beside the list.
    expect(screen.getByRole('heading', { level: 2, name: 'Aino Esimerkki' })).toBeInTheDocument();

    await user.type(screen.getByLabelText('Hae asiakasta tai reittiä'), 'pankkiasiointi');
    expect(within(list).getAllByRole('link')).toHaveLength(1);
    expect(within(list).getByRole('link', { name: /Hilma Esimerkki/ })).toBeInTheDocument();

    clientTab.focus();
    await user.keyboard('{ArrowRight}');
    expect(within(tabs).getByRole('tab', { name: 'Omat reitit' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByRole('button', { name: 'Uusi oma reitti' })).toBeInTheDocument();
    const own = screen.getByRole('navigation', { name: 'Omat reitit' });
    expect(within(own).getByRole('link', { name: /Koti–Pankki/ })).toHaveTextContent('8,6 km');
    await user.type(screen.getByLabelText('Hae omista reiteistä'), 'posti');
    expect(within(own).getAllByRole('link').map((link) => link.textContent)).toEqual([
      'Koti–Posti8 km',
      'Tarvikkeiden hankinta17,9 km',
    ]);

    await user.keyboard('{End}');
    await user.click(within(tabs).getByRole('tab', { name: 'Asiointikohteet' }));
    expect(await screen.findByRole('button', { name: 'Uusi asiointikohde' })).toBeInTheDocument();
    const places = screen.getByRole('navigation', { name: 'Asiointikohteet' });
    const shop = within(places).getByRole('link', { name: /Hilman lähikauppa/ });
    expect(shop).toHaveTextContent('S-market Esimerkkilä, Kauppakuja 1, Esimerkkilä');
    expect(shop).toHaveTextContent('Hilma Esimerkki');
    await user.type(screen.getByLabelText('Hae asiointikohdetta'), 'rautakuja');
    expect(within(places).getAllByRole('link')).toHaveLength(1);
  });

  it('shows the routes of a client and the chosen route with its places, legs and total', async () => {
    renderRoute('/reitit/reitti/client-6');
    const route = await screen.findByRole('region', { name: 'Hilman lähikauppa' });
    expect(screen.getByRole('heading', { level: 2, name: 'Hilma Esimerkki' })).toBeInTheDocument();
    expect(within(route).getByText('(lähtö)')).toBeInTheDocument();
    expect(within(route).getByText('(paluu)')).toBeInTheDocument();
    expect(within(route).getByText('2,1 km')).toBeInTheDocument();
    expect(within(route).getByText('2,3 km')).toBeInTheDocument();
    expect(within(route).getByText('esimerkkietäisyys')).toBeInTheDocument();
    expect(within(route).getByRole('button', { name: 'Poista' })).toBeInTheDocument();
  });

  it('never offers deleting the home visit and edits only its kilometres', async () => {
    const user = userEvent.setup();
    renderRoute('/reitit/asiakas/7');
    const route = await screen.findByRole('region', { name: 'Kotikäynti' });
    expect(within(route).queryByRole('button', { name: 'Poista' })).not.toBeInTheDocument();
    await user.click(within(route).getByRole('button', { name: 'Muokkaa' }));
    const form = screen.getByRole('form', { name: 'Muokkaa reittiä' });
    expect(within(form).queryByLabelText('Reitin nimi')).not.toBeInTheDocument();
    expect(within(form).queryByRole('combobox')).not.toBeInTheDocument();
    const back = within(form).getByLabelText('Osuus 2: Aino Esimerkki – Koti, kilometrit');
    await user.clear(back);
    await user.type(back, '3,5');
    expect(within(form).getByText('6,6 km')).toBeInTheDocument();
    await user.click(within(form).getByRole('button', { name: 'Tallenna reitti' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Reitti tallennettu.');
    const saved = await previewVisitGateway.loadClientRoutes(7);
    expect(saved[0]).toMatchObject({ name: 'Kotikäynti' });
    expect(saved[0].legs[1].distanceKm).toBe('3.50');
  });

  it('validates and adds a client route with a stop, which the visit views then offer', async () => {
    const user = userEvent.setup();
    renderRoute('/reitit/uusi?tyyppi=asiakas&asiakas=3');
    const form = await screen.findByRole('form', { name: 'Uusi reitti' });
    expect(within(form).getByRole('button', { name: 'Asiakasreitti' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(form).getByRole('combobox', { name: 'Asiakas' })).toHaveValue('Esimerkkiasiakas 3');
    expect(within(form).getByRole('combobox', { name: 'Määränpää' })).toHaveValue('Esimerkkiasiakas 3');
    await user.click(within(form).getByRole('button', { name: 'Tallenna reitti' }));
    expect(within(form).getByText('Anna reitille nimi.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Reitin nimi')).toHaveFocus();

    await user.type(within(form).getByLabelText('Reitin nimi'), 'Postin kautta');
    await user.click(within(form).getByRole('button', { name: 'Lisää välikohde' }));
    expect(within(form).getByRole('combobox', { name: 'Välikohde 1' })).toHaveFocus();
    await choose('Välikohde 1', 'pos', /^Posti/);
    expect(within(form).getByLabelText('Osuus 1: Koti – Posti, kilometrit')).toHaveValue('3,90');
    await user.click(within(form).getByRole('button', { name: 'Tallenna reitti' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Reitti tallennettu.');
    expect(screen.getByRole('status')).toHaveTextContent('Kehitysesikatselu');
    const offered = await previewVisitGateway.loadClientRoutes(3);
    expect(names(offered)).toEqual(['Kotikäynti', 'Postin kautta']);
    expect(offered[1].legs.map((leg) => `${leg.from}>${leg.to}`)).toEqual([
      'Koti>Posti',
      'Posti>Esimerkkiasiakas 3',
      'Esimerkkiasiakas 3>Koti',
    ]);
  });

  it('copies a route as Kopio – name into the edit form and deletes a route behind a confirmation', async () => {
    const user = userEvent.setup();
    renderRoute('/reitit/reitti/own-3');
    const detail = await screen.findByRole('article', { name: 'Koti–Pankki' });
    await user.click(within(detail).getByRole('button', { name: 'Kopioi' }));
    const form = await screen.findByRole('form', { name: 'Muokkaa reittiä' });
    expect(within(form).getByLabelText('Reitin nimi')).toHaveValue('Kopio – Koti–Pankki');
    expect(within(form).getByRole('button', { name: 'Oma reitti' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(form).getByRole('button', { name: 'Asiakasreitti' })).toBeDisabled();
    await user.click(within(form).getByRole('button', { name: 'Peruuta' }));

    const copy = await screen.findByRole('article', { name: 'Kopio – Koti–Pankki' });
    const remove = within(copy).getByRole('button', { name: 'Poista' });
    await user.click(remove);
    const dialog = screen.getByRole('alertdialog', { name: 'Poistetaanko reitti?' });
    expect(dialog).toHaveTextContent('Aiemmin kirjatut matkat eivät muutu.');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(remove).toHaveFocus();
    await user.click(remove);
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Poista reitti' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Reitti poistettu.');
    expect(names((await previewVisitGateway.loadOwnRoutes()) ?? [])).not.toContain('Kopio – Koti–Pankki');
  });

  it('adds a place from the example search with an alias and a client, and names its routes when deleted', async () => {
    const user = userEvent.setup();
    renderRoute('/reitit/kohteet/uusi');
    const form = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    await user.click(within(form).getByRole('button', { name: 'Hae kohde' }));
    await user.type(within(form).getByLabelText('Asiointikohde'), 'kirjasto{Enter}');
    const result = await within(form).findByRole('button', { name: /Esimerkkikirjasto/ });
    expect(result).toHaveTextContent('Esimerkkihakutulos');
    await user.click(result);
    const ownName = within(form).getByLabelText('Oma nimi kohteelle');
    await user.clear(ownName);
    await user.type(ownName, 'Pena kirjasto');
    await user.click(within(form).getByRole('button', { name: 'Käytä kohdetta' }));
    expect(within(form).getByLabelText('Oma nimi')).toHaveValue('Pena kirjasto');
    expect(within(form).getByLabelText('Virallinen nimi')).toHaveValue('Esimerkkikirjasto');
    expect(within(form).getByLabelText('Osoite')).toHaveValue('Kirjastonkatu 3, Esimerkkilä');
    await choose('Asiakas', 'pena', 'Pena Esimerkki');
    await user.click(within(form).getByRole('button', { name: 'Tallenna kohde' }));

    const detail = await screen.findByRole('article', { name: 'Pena kirjasto' });
    expect(within(detail).getByRole('link', { name: 'Pena Esimerkki' })).toHaveAttribute('href', '/asiakkaat/5');
    expect(await previewVisitGateway.places?.loadPlaces()).toContain('Pena kirjasto');

    await user.click(within(screen.getByRole('navigation', { name: 'Asiointikohteet' })).getByRole('link', { name: /^Posti/ }));
    const post = await screen.findByRole('article', { name: 'Posti' });
    await user.click(within(post).getByRole('button', { name: 'Poista' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Poistetaanko kohde?' });
    expect(dialog).toHaveTextContent('Reitit säilyttävät tallennetut osuutensa.');
    expect(within(dialog).getByText('Koti–Posti')).toBeInTheDocument();
    expect(within(dialog).getByText('Tarvikkeiden hankinta')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Poista kohde' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Kohde poistettu.');
    const routes = (await previewVisitGateway.loadOwnRoutes()) ?? [];
    const kept = routes.find((route) => route.name === 'Koti–Posti');
    expect(kept?.legs[0]).toMatchObject({ to: 'Posti', distanceKm: '3.90' });
  });

  it('shows the list and one record at a time on a compact screen', async () => {
    stubCompact();
    const user = userEvent.setup();
    renderRoute('/reitit');
    const list = await screen.findByRole('navigation', { name: 'Asiakkaat ja reitit' });
    expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument();
    await user.click(within(list).getByRole('link', { name: /Hilma Esimerkki/ }));
    expect(screen.queryByRole('navigation', { name: 'Asiakkaat ja reitit' })).not.toBeInTheDocument();
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: /Hilman pankkiasiointi/ }));
    expect(screen.getByRole('heading', { level: 2, name: 'Hilman pankkiasiointi' })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Hilma Esimerkki' }));
    await user.click(screen.getByRole('link', { name: 'Asiakasreitit' }));
    expect(screen.getByRole('navigation', { name: 'Asiakkaat ja reitit' })).toBeInTheDocument();
  });

  it('keeps an open place form and route form when the width crosses the compact limit', async () => {
    const setCompact = stubSwitchableMedia(false);
    const user = userEvent.setup();
    render(
      <StrictMode>
        <MemoryRouter initialEntries={['/reitit/kohteet/uusi']}>
          <AppRoutes />
        </MemoryRouter>
      </StrictMode>,
    );
    const placeForm = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    await user.type(within(placeForm).getByLabelText('Oma nimi'), 'Säilyvä kohde');
    await user.type(within(placeForm).getByLabelText('Osoite'), 'Säilyväkatu 1');
    for (const compact of [true, false, true, false]) {
      setCompact(compact);
      expect(screen.getByRole('form', { name: 'Uusi asiointikohde' })).toBe(placeForm);
    }
    expect(within(placeForm).getByLabelText('Oma nimi')).toHaveValue('Säilyvä kohde');
    expect(within(placeForm).getByLabelText('Osoite')).toHaveValue('Säilyväkatu 1');
    // The compact form page shows no tabs, and no panel is named by a missing tab.
    setCompact(true);
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(screen.queryByRole('tabpanel')).not.toBeInTheDocument();
    setCompact(false);
    expect(screen.getByRole('tabpanel')).toContainElement(placeForm);

    // The typed place is dropped only when the user agrees to it.
    await user.click(screen.getByRole('tab', { name: 'Omat reitit' }));
    await user.click(within(screen.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' })).getByRole('button', { name: 'Hylkää muutokset' }));
    await user.click(screen.getByRole('button', { name: 'Uusi oma reitti' }));
    const routeForm = await screen.findByRole('form', { name: 'Uusi reitti' });
    await user.type(within(routeForm).getByLabelText('Reitin nimi'), 'Säilyvä reitti');
    await user.click(within(routeForm).getByRole('button', { name: 'Lisää välikohde' }));
    for (const compact of [true, false]) {
      setCompact(compact);
      expect(screen.getByRole('form', { name: 'Uusi reitti' })).toBe(routeForm);
    }
    expect(within(routeForm).getByLabelText('Reitin nimi')).toHaveValue('Säilyvä reitti');
    expect(within(routeForm).getByRole('combobox', { name: 'Välikohde 1' })).toBeInTheDocument();
  });

  it('keeps an open place form while the shared data changes and a save is under way', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    let finishSave: () => void = () => {};
    const create = previewRouteGateway.createPlace.bind(previewRouteGateway);
    const slowCreate = vi.spyOn(previewRouteGateway, 'createPlace').mockImplementation(
      (request) =>
        new Promise((resolve) => {
          finishSave = () => resolve(create(request));
        }),
    );
    renderRoute('/reitit/kohteet/uusi');
    const form = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    await user.type(within(form).getByLabelText('Oma nimi'), 'Kesken oleva kohde');
    // Another view changes the shared data while the form is open.
    await previewRouteGateway.createRoute({
      kind: 'own',
      clientId: null,
      name: 'Rinnakkainen reitti',
      description: '',
      legs: [{ from: 'Koti', to: 'Posti', distanceKm: '3.90' }],
    });
    expect(within(form).getByLabelText('Oma nimi')).toHaveValue('Kesken oleva kohde');

    // A second click while saving sends nothing more, and the typed values stay until the save ends.
    const save = within(form).getByRole('button', { name: 'Tallenna kohde' });
    await user.click(save);
    expect(within(form).getByRole('button', { name: 'Tallennetaan…' })).toBeDisabled();
    await user.click(within(form).getByRole('button', { name: 'Tallennetaan…' }));
    expect(slowCreate).toHaveBeenCalledTimes(1);
    expect(within(form).getByLabelText('Oma nimi')).toHaveValue('Kesken oleva kohde');
    await act(async () => finishSave());
    expect(await screen.findByRole('status')).toHaveTextContent('Kohde tallennettu.');
    slowCreate.mockRestore();
  });

  it('asks before a form with changes is left by a link, a tab, the add button or the app navigation', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    renderRoute('/reitit/kohteet/uusi');
    const form = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    const leaveDialog = () => screen.queryByRole('alertdialog', { name: 'Hylätäänkö muutokset?' });

    // An unchanged form is left at once.
    await user.click(screen.getByRole('tab', { name: 'Omat reitit' }));
    expect(leaveDialog()).not.toBeInTheDocument();
    expect(await screen.findByRole('navigation', { name: 'Omat reitit' })).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Asiointikohteet' }));
    await user.click(screen.getByRole('button', { name: 'Uusi asiointikohde' }));
    const opened = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    await user.type(within(opened).getByLabelText('Oma nimi'), 'Keskeneräinen');
    expect(form).not.toBe(opened);

    // Staying keeps every typed value; Escape stays too.
    const places = screen.getByRole('navigation', { name: 'Asiointikohteet' });
    await user.click(within(places).getByRole('link', { name: /^Toimisto/ }));
    expect(leaveDialog()).toBeInTheDocument();
    await user.click(within(leaveDialog() as HTMLElement).getByRole('button', { name: 'Jatka muokkausta' }));
    expect(leaveDialog()).not.toBeInTheDocument();
    expect(within(opened).getByLabelText('Oma nimi')).toHaveValue('Keskeneräinen');
    await user.click(screen.getByRole('tab', { name: 'Asiakasreitit' }));
    expect(leaveDialog()).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(leaveDialog()).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Uusi asiointikohde' }));
    expect(leaveDialog()).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await user.click(within(screen.getByRole('navigation', { name: 'Päänavigaatio' })).getByRole('button', { name: 'Asiakkaat' }));
    expect(leaveDialog()).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('form', { name: 'Uusi asiointikohde' })).toBe(opened);
    expect(within(opened).getByLabelText('Oma nimi')).toHaveValue('Keskeneräinen');

    // Reloading or closing the page asks the browser's own question.
    const unload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(unload);
    expect(unload.defaultPrevented).toBe(true);

    // Dropping the changes follows the link that was clicked.
    await user.click(within(screen.getByRole('navigation', { name: 'Asiointikohteet' })).getByRole('link', { name: /^Toimisto/ }));
    await user.click(within(leaveDialog() as HTMLElement).getByRole('button', { name: 'Hylkää muutokset' }));
    expect(await screen.findByRole('article', { name: 'Toimisto' })).toBeInTheDocument();
    const afterLeaving = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(afterLeaving);
    expect(afterLeaving.defaultPrevented).toBe(false);

    // Peruuta is an explicit cancel: it drops the changes without asking.
    await user.click(screen.getByRole('button', { name: 'Uusi asiointikohde' }));
    const again = await screen.findByRole('form', { name: 'Uusi asiointikohde' });
    await user.type(within(again).getByLabelText('Oma nimi'), 'Peruttava');
    await user.click(within(again).getByRole('button', { name: 'Peruuta' }));
    expect(leaveDialog()).not.toBeInTheDocument();
    expect(screen.queryByRole('form', { name: 'Uusi asiointikohde' })).not.toBeInTheDocument();

    // The app navigation leaves after the user agrees.
    await user.click(screen.getByRole('button', { name: 'Uusi asiointikohde' }));
    await user.type(within(await screen.findByRole('form', { name: 'Uusi asiointikohde' })).getByLabelText('Oma nimi'), 'X');
    await user.click(within(screen.getByRole('navigation', { name: 'Päänavigaatio' })).getByRole('button', { name: 'Asiakkaat' }));
    await user.click(within(leaveDialog() as HTMLElement).getByRole('button', { name: 'Hylkää muutokset' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Asiakkaat' })).toBeInTheDocument();
  });

  it('saves and copies once on a double click and moves the focus to the saved record', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    const ownNames = async () => names((await previewVisitGateway.loadOwnRoutes()) ?? []);
    renderRoute('/reitit/uusi?tyyppi=oma');
    const form = await screen.findByRole('form', { name: 'Uusi reitti' });
    await user.type(within(form).getByLabelText('Reitin nimi'), 'Tuplaklikkaus');
    await choose('Määränpää', 'toimi', /^Toimisto/);
    await user.dblClick(within(form).getByRole('button', { name: 'Tallenna reitti' }));
    const detail = await screen.findByRole('article', { name: 'Tuplaklikkaus' });
    expect((await ownNames()).filter((name) => name === 'Tuplaklikkaus')).toHaveLength(1);
    expect(document.activeElement).toBe(within(detail).getByRole('heading', { level: 2, name: 'Tuplaklikkaus' }));

    await user.dblClick(within(detail).getByRole('button', { name: 'Kopioi' }));
    expect(await screen.findByRole('form', { name: 'Muokkaa reittiä' })).toBeInTheDocument();
    expect((await ownNames()).filter((name) => name === 'Kopio – Tuplaklikkaus')).toHaveLength(1);
  });

  it('opens the form again empty when the dropped changes were left towards the same address', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    renderRoute('/reitit/uusi?tyyppi=asiakas&asiakas=6');
    const form = await screen.findByRole('form', { name: 'Uusi reitti' });
    await user.type(within(form).getByLabelText('Reitin nimi'), 'Sama osoite');
    await user.click(screen.getByRole('button', { name: 'Uusi asiakasreitti' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' });
    expect(dialog).toHaveAccessibleDescription('Tallentamattomat muutokset menetetään.');
    await user.click(within(dialog).getByRole('button', { name: 'Hylkää muutokset' }));
    const reopened = screen.getByRole('form', { name: 'Uusi reitti' });
    expect(within(reopened).getByLabelText('Reitin nimi')).toHaveValue('');

    // Typing again arms the question again.
    await user.type(within(reopened).getByLabelText('Reitin nimi'), 'Uudestaan');
    await user.click(screen.getByRole('tab', { name: 'Omat reitit' }));
    expect(screen.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' })).toBeInTheDocument();
  });

  it('returns the focus to the chosen tab when an arrow key asked and the user stays in the form', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    renderRoute('/reitit/uusi?tyyppi=asiakas&asiakas=6');
    const form = await screen.findByRole('form', { name: 'Uusi reitti' });
    await user.type(within(form).getByLabelText('Reitin nimi'), 'Nuolinäppäin');
    screen.getByRole('tab', { name: 'Asiakasreitit' }).focus();
    await user.keyboard('{ArrowRight}');
    const dialog = screen.getByRole('alertdialog', { name: 'Hylätäänkö muutokset?' });
    await user.click(within(dialog).getByRole('button', { name: 'Jatka muokkausta' }));
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Asiakasreitit' })).toHaveFocus());
    expect(within(form).getByLabelText('Reitin nimi')).toHaveValue('Nuolinäppäin');
  });

  it('does not ask when a return leg is removed and added back unchanged', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    renderRoute('/reitit/reitti/client-6/muokkaa');
    const form = await screen.findByRole('form', { name: 'Muokkaa reittiä' });
    const back = within(form).getByRole('checkbox', { name: 'Sisällytä paluumatka' });
    await user.click(back);
    await user.click(back);
    await user.click(screen.getByRole('tab', { name: 'Omat reitit' }));
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    expect(await screen.findByRole('navigation', { name: 'Omat reitit' })).toBeInTheDocument();
  });

  it('saves, shows and copies the description of a route', async () => {
    stubSwitchableMedia(false);
    const user = userEvent.setup();
    renderRoute('/reitit/uusi?tyyppi=oma');
    const form = await screen.findByRole('form', { name: 'Uusi reitti' });
    await user.type(within(form).getByLabelText('Reitin nimi'), 'Kuvattu reitti');
    await user.type(within(form).getByLabelText('Kuvaus'), '  Toimiston kautta kotiin.  ');
    await choose('Määränpää', 'toimi', /^Toimisto/);
    await user.click(within(form).getByRole('button', { name: 'Tallenna reitti' }));

    const detail = await screen.findByRole('article', { name: 'Kuvattu reitti' });
    expect(within(detail).getByText('Kuvaus')).toBeInTheDocument();
    expect(within(detail).getByText('Toimiston kautta kotiin.')).toBeInTheDocument();
    const saved = ((await previewVisitGateway.loadOwnRoutes()) ?? []).find((route) => route.name === 'Kuvattu reitti');
    expect(saved?.description).toBe('Toimiston kautta kotiin.');

    await user.click(within(detail).getByRole('button', { name: 'Kopioi' }));
    const copy = await screen.findByRole('form', { name: 'Muokkaa reittiä' });
    expect(within(copy).getByLabelText('Reitin nimi')).toHaveValue('Kopio – Kuvattu reitti');
    expect(within(copy).getByLabelText('Kuvaus')).toHaveValue('Toimiston kautta kotiin.');
  });

  it('tells on a compact screen that an own route or a place was deleted', async () => {
    stubCompact();
    const user = userEvent.setup();
    const route = await previewRouteGateway.createRoute({
      kind: 'own',
      clientId: null,
      name: 'Puhelimen poistoreitti',
      description: '',
      legs: [{ from: 'Koti', to: 'Posti', distanceKm: '3.90' }],
    });
    const place = await previewRouteGateway.createPlace({
      alias: 'Puhelimen poistokohde',
      officialName: '',
      address: 'Poistokatu 1, Esimerkkilä',
      clientId: null,
      found: null,
    });

    const first = renderRoute(`/reitit/reitti/${route.id}`);
    const detail = await screen.findByRole('article', { name: 'Puhelimen poistoreitti' });
    await user.click(within(detail).getByRole('button', { name: 'Poista' }));
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Poista reitti' }));
    expect(await screen.findByRole('navigation', { name: 'Omat reitit' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Reitti poistettu.');
    first.unmount();

    renderRoute(`/reitit/kohteet/${place.id}`);
    const placeDetail = await screen.findByRole('article', { name: 'Puhelimen poistokohde' });
    await user.click(within(placeDetail).getByRole('button', { name: 'Poista' }));
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Poista kohde' }));
    expect(await screen.findByRole('navigation', { name: 'Asiointikohteet' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Kohde poistettu.');
  });

  it('tells when the route of the address does not exist', async () => {
    renderRoute('/reitit/reitti/client-9999');
    expect(await screen.findByText('Reittiä tai kohdetta ei löytynyt.')).toBeInTheDocument();
  });
});
