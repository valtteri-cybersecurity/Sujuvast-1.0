import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';
import { previewVisitGateway } from '../../src/mocks/visitFixtures';

// The preview data is one in-memory source shared by the tests of this file, so every test
// uses names of its own.

function stubCompact(matches: boolean) {
  vi.stubGlobal('matchMedia', () => ({
    matches,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

afterEach(() => vi.unstubAllGlobals());

function renderRoute(route: string) {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

function clientList() {
  return screen.getByRole('navigation', { name: 'Asiakaslista' });
}

function serviceList() {
  return screen.getByRole('navigation', { name: 'Palvelulista' });
}

async function clientOptionNames() {
  const options = await previewVisitGateway.loadOptions();
  return options.clients.map((option) => option.name);
}

describe('Asiakkaat', () => {
  it('lists the active clients, opens the first one and searches by name, phone and address', async () => {
    const user = userEvent.setup();
    renderRoute('/asiakkaat');
    await screen.findByRole('navigation', { name: 'Asiakaslista' });
    // The list is in alphabetical order, so the first client of the preview data is Aino Esimerkki.
    expect(within(clientList()).getByRole('link', { name: 'Aino Esimerkki' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('heading', { name: 'Aino Esimerkki', level: 2 })).toBeInTheDocument();
    expect(within(clientList()).queryByRole('link', { name: 'Arkistoitu esimerkkiasiakas' })).not.toBeInTheDocument();
    await user.click(within(clientList()).getByRole('link', { name: 'Esimerkkiasiakas 1' }));
    expect(within(clientList()).getByRole('link', { name: 'Esimerkkiasiakas 1' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByRole('heading', { name: 'Esimerkkiasiakas 1', level: 2 })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '040 000 0001' })).toHaveAttribute('href', 'tel:0400000001');
    expect(screen.getByText('Esimerkkikatu 1, 00100 Esimerkkilä')).toBeInTheDocument();
    // Perustiedot shows the default service; Palveluasetukset the linked services and the routes,
    // from the same preview data as the visit views.
    const settings = screen.getByRole('region', { name: 'Palveluasetukset' });
    expect(within(settings).getByText('Asiakaskäynti')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Palvelut' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Palveluasetukset' }));
    const services = screen.getByRole('region', { name: 'Palvelut' });
    expect(within(services).getByText('Asiakaskäynti')).toBeInTheDocument();
    expect(within(services).getByText('32,00 €/h')).toBeInTheDocument();
    const routes = screen.getByRole('region', { name: 'Tallennetut reitit' });
    expect(await within(routes).findByText('Hilman apteekkikäynti')).toBeInTheDocument();
    expect(within(routes).getByText('Aamukierros')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: 'Perustiedot' }));
    await user.type(screen.getByLabelText('Hae asiakasta'), 'kauppakuja');
    expect(within(clientList()).getAllByRole('link')).toHaveLength(1);
    expect(within(clientList()).getByRole('link', { name: 'Esimerkkiasiakas 2' })).toBeInTheDocument();

    await user.clear(screen.getByLabelText('Hae asiakasta'));
    await user.type(screen.getByLabelText('Hae asiakasta'), 'ei ketään');
    expect(within(clientList()).getByText('Hakua vastaavia asiakkaita ei löytynyt.')).toBeInTheDocument();
    expect(screen.getByText('Asiakkaita: 0')).toBeInTheDocument();

    await user.clear(screen.getByLabelText('Hae asiakasta'));
    await user.selectOptions(screen.getByLabelText('Näytä'), 'archived');
    expect(within(clientList()).getAllByRole('link')).toHaveLength(1);
    expect(within(clientList()).getByRole('link', { name: 'Arkistoitu esimerkkiasiakas' })).toBeInTheDocument();
  });

  it('validates and adds a client, who is then offered for new visits', async () => {
    const user = userEvent.setup();
    renderRoute('/asiakkaat');
    await user.click(await screen.findByRole('button', { name: 'Uusi asiakas' }));
    const form = screen.getByRole('form', { name: 'Uusi asiakas' });

    await user.click(within(form).getByRole('button', { name: 'Tallenna' }));
    expect(within(form).getByText('Anna etunimi.')).toBeInTheDocument();
    expect(within(form).getByText('Anna sukunimi.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Etunimi')).toHaveAttribute('aria-invalid', 'true');

    await user.type(within(form).getByLabelText('Etunimi'), 'Uusi');
    expect(within(form).queryByText('Anna etunimi.')).not.toBeInTheDocument();
    await user.type(within(form).getByLabelText('Sukunimi'), 'Lisäasiakas');
    await user.type(within(form).getByLabelText('Puhelin'), '040 abc');
    await user.type(within(form).getByLabelText('Katuosoite'), 'Testitie 2');
    await user.type(within(form).getByLabelText('Postinumero'), '00500');
    await user.type(within(form).getByLabelText('Postitoimipaikka'), 'Esimerkkilä');
    await user.click(within(form).getByRole('button', { name: 'Tallenna' }));
    expect(within(form).getByText('Anna puhelinnumero numeroina, esimerkiksi 040 123 4567.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Puhelin')).toHaveFocus();

    await user.clear(within(form).getByLabelText('Puhelin'));
    await user.type(within(form).getByLabelText('Puhelin'), '040 000 0099');
    // The email and the linked services are in the additional options.
    expect(within(form).getByLabelText('Sähköposti')).not.toBeVisible();
    await user.click(within(form).getByRole('button', { name: /Lisävalinnat/ }));
    await user.type(within(form).getByLabelText('Sähköposti'), 'uusi@example.com');
    await user.click(within(form).getByLabelText('Asennustyö'));
    await user.click(within(form).getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByRole('heading', { name: 'Uusi Lisäasiakas', level: 2 })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Asiakas tallennettu.');
    expect(screen.getByRole('status')).toHaveTextContent('Kehitysesikatselu');
    expect(screen.getByText('Testitie 2, 00500 Esimerkkilä')).toBeInTheDocument();
    expect(within(clientList()).getByRole('link', { name: 'Uusi Lisäasiakas' })).toHaveAttribute('aria-current', 'page');

    const options = await previewVisitGateway.loadOptions();
    const added = options.clients.find((option) => option.name === 'Uusi Lisäasiakas');
    expect(added).toEqual({
      id: expect.any(Number),
      name: 'Uusi Lisäasiakas',
      defaultServiceId: 2,
      travel: { area: 'Testitie 2, 00500 Esimerkkilä' },
    });
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it('edits a client and cancels without saving', async () => {
    const user = userEvent.setup();
    renderRoute('/asiakkaat/3');
    await user.click(await screen.findByRole('button', { name: 'Muokkaa' }));
    let form = screen.getByRole('form', { name: 'Muokkaa asiakasta' });
    expect(within(form).getByLabelText('Etunimi')).toHaveValue('Esimerkkiasiakas');
    await user.clear(within(form).getByLabelText('Katuosoite'));
    await user.type(within(form).getByLabelText('Katuosoite'), 'Peruttu 9');
    await user.click(within(form).getByRole('button', { name: 'Peruuta' }));
    expect(screen.getByText('Puistotie 3, 00300 Esimerkkilä')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Muokkaa' }));
    form = screen.getByRole('form', { name: 'Muokkaa asiakasta' });
    await user.clear(within(form).getByLabelText('Sukunimi'));
    await user.type(within(form).getByLabelText('Sukunimi'), '3 muokattu');
    await user.clear(within(form).getByLabelText('Postinumero'));
    await user.click(within(form).getByRole('button', { name: 'Tallenna muutokset' }));
    expect(await screen.findByRole('heading', { name: 'Esimerkkiasiakas 3 muokattu', level: 2 })).toBeInTheDocument();
    expect(screen.getByText('Puistotie 3, Esimerkkilä')).toBeInTheDocument();
    expect(await clientOptionNames()).toContain('Esimerkkiasiakas 3 muokattu');
  });

  it('archives a client out of new visits and restores it', async () => {
    const user = userEvent.setup();
    renderRoute('/asiakkaat/2');
    await user.click(await screen.findByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Arkistoi asiakas' }));

    expect(await screen.findByText('Arkistoitu')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Asiakas arkistoitu.');
    expect(within(clientList()).queryByRole('link', { name: 'Esimerkkiasiakas 2' })).not.toBeInTheDocument();
    expect(await clientOptionNames()).not.toContain('Esimerkkiasiakas 2');

    await user.click(screen.getByRole('button', { name: 'Palauta aktiiviseksi' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Asiakas palautettu aktiiviseksi.');
    expect(screen.queryByText('Arkistoitu')).not.toBeInTheDocument();
    expect(within(clientList()).getByRole('link', { name: 'Esimerkkiasiakas 2' })).toBeInTheDocument();
    expect(await clientOptionNames()).toContain('Esimerkkiasiakas 2');
  });

  it('shows one area at a time on a compact screen', async () => {
    stubCompact(true);
    const user = userEvent.setup();
    renderRoute('/asiakkaat');
    await screen.findByRole('navigation', { name: 'Asiakaslista' });
    await user.click(within(clientList()).getByRole('link', { name: 'Esimerkkiasiakas 1' }));
    expect(screen.queryByRole('navigation', { name: 'Asiakaslista' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Esimerkkiasiakas 1', level: 2 })).toBeInTheDocument();
    await user.click(screen.getByRole('link', { name: 'Asiakkaat' }));
    expect(clientList()).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 2 })).not.toBeInTheDocument();
  });

  it('tells when the client of the address does not exist', async () => {
    renderRoute('/asiakkaat/9999');
    expect(await screen.findByText('Asiakasta ei löytynyt.')).toBeInTheDocument();
  });
});

describe('Palvelut', () => {
  it('lists the services with their hourly prices and searches them', async () => {
    const user = userEvent.setup();
    renderRoute('/palvelut');
    await screen.findByRole('navigation', { name: 'Palvelulista' });
    const first = within(serviceList()).getByRole('link', { name: /Asennustyö/ });
    expect(first).toHaveTextContent('45,50 €/h');
    expect(first).toHaveAttribute('aria-current', 'page');
    expect(within(serviceList()).queryByRole('link', { name: /Ylläpitotyö/ })).not.toBeInTheDocument();
    expect(screen.getByText('Laitteiden ja tarvikkeiden asennus.')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Hae palvelua'), 'konsult');
    expect(within(serviceList()).getAllByRole('link')).toHaveLength(1);
  });

  it('validates and adds a service that the visit views offer with its price', async () => {
    const user = userEvent.setup();
    renderRoute('/palvelut/uusi');
    const form = await screen.findByRole('form', { name: 'Uusi palvelu' });
    await user.type(within(form).getByLabelText('Hinta €/h'), '12,345');
    await user.click(within(form).getByRole('button', { name: 'Tallenna' }));
    expect(within(form).getByText('Anna palvelun nimi.')).toBeInTheDocument();
    expect(within(form).getByText('Anna hinta euroina, esimerkiksi 32,50.')).toBeInTheDocument();
    expect(within(form).getByLabelText('Palvelun nimi')).toHaveFocus();

    await user.type(within(form).getByLabelText('Palvelun nimi'), 'Testipalvelu');
    await user.type(within(form).getByLabelText('Kuvaus'), 'Lyhyt kuvaus.');
    await user.clear(within(form).getByLabelText('Hinta €/h'));
    await user.type(within(form).getByLabelText('Hinta €/h'), '27,5');
    await user.click(within(form).getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByRole('heading', { name: 'Testipalvelu', level: 2 })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Palvelu tallennettu.');
    expect(screen.getByText('27,50 €/h', { selector: 'dd' })).toBeInTheDocument();
    const options = await previewVisitGateway.loadOptions();
    expect(options.services.find((option) => option.name === 'Testipalvelu')).toEqual({
      id: expect.any(Number),
      name: 'Testipalvelu',
      defaultHourlyRate: '27.50',
    });
  });

  it('uses the edited hourly price as the default price of a new visit, which can still be changed', async () => {
    const user = userEvent.setup();
    const view = renderRoute('/palvelut/1');
    await user.click(await screen.findByRole('button', { name: 'Muokkaa' }));
    const form = screen.getByRole('form', { name: 'Muokkaa palvelua' });
    expect(within(form).getByLabelText('Hinta €/h')).toHaveValue('32,00');
    await user.clear(within(form).getByLabelText('Hinta €/h'));
    await user.type(within(form).getByLabelText('Hinta €/h'), '36');
    await user.click(within(form).getByRole('button', { name: 'Tallenna muutokset' }));
    expect(await screen.findByText('36,00 €/h', { selector: 'dd' })).toBeInTheDocument();
    view.unmount();

    renderRoute('/luo-kaynti');
    await user.selectOptions(await screen.findByLabelText('Palvelu'), '1');
    const price = screen.getByLabelText('Hinta €/h');
    expect(price).toHaveValue('36,00');
    await user.clear(price);
    await user.type(price, '40');
    expect(price).toHaveValue('40');
  });

  it('archives a service out of new visits and restores it', async () => {
    const user = userEvent.setup();
    renderRoute('/palvelut/3');
    await user.click(await screen.findByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Arkistoi palvelu' }));
    expect(await screen.findByText('Arkistoitu')).toBeInTheDocument();
    let options = await previewVisitGateway.loadOptions();
    expect(options.services.map((option) => option.name)).not.toContain('Konsultointi');

    await user.selectOptions(screen.getByLabelText('Näytä'), 'archived');
    expect(within(serviceList()).getByRole('link', { name: /Konsultointi/ })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Palauta aktiiviseksi' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Palvelu palautettu aktiiviseksi.');
    options = await previewVisitGateway.loadOptions();
    expect(options.services.map((option) => option.name)).toContain('Konsultointi');
  });
});

describe('client tabs', () => {
  it('are real tabs with roving focus and arrow, Home and End keys', async () => {
    const user = userEvent.setup();
    renderRoute('/asiakkaat/1');
    const list = await screen.findByRole('tablist', { name: 'Asiakkaan välilehdet' });
    const basic = within(list).getByRole('tab', { name: 'Perustiedot' });
    const settings = within(list).getByRole('tab', { name: 'Palveluasetukset' });
    expect(basic).toHaveAttribute('aria-selected', 'true');
    expect(basic).toHaveAttribute('tabindex', '0');
    expect(settings).toHaveAttribute('aria-selected', 'false');
    expect(settings).toHaveAttribute('tabindex', '-1');
    const basicPanel = screen.getByRole('tabpanel', { name: 'Perustiedot' });
    expect(basic).toHaveAttribute('aria-controls', basicPanel.id);

    // Tab enters the tab list on the chosen tab only.
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.click(screen.getByRole('button', { name: 'Lisävalinnat' }));
    await user.tab();
    expect(basic).toHaveFocus();
    await user.keyboard('{ArrowRight}');
    expect(settings).toHaveFocus();
    expect(settings).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel', { name: 'Palveluasetukset' })).toBeVisible();
    expect(screen.queryByRole('tabpanel', { name: 'Perustiedot' })).not.toBeInTheDocument();
    await user.keyboard('{ArrowRight}');
    expect(basic).toHaveFocus();
    await user.keyboard('{ArrowLeft}');
    expect(settings).toHaveFocus();
    await user.keyboard('{Home}');
    expect(basic).toHaveFocus();
    expect(basic).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{End}');
    expect(settings).toHaveAttribute('aria-selected', 'true');
    // Tab leaves the tab list for the panel.
    await user.tab();
    expect(screen.getByRole('tabpanel', { name: 'Palveluasetukset' })).toHaveFocus();
  });
});

describe('services table', () => {
  function stubWide() {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('min-width: 1200px'),
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
  }

  it('lists the services as a table on a wide screen and opens, edits and archives from it', async () => {
    stubWide();
    const user = userEvent.setup();
    renderRoute('/palvelut');
    const table = await screen.findByRole('table', { name: 'Palvelut' });
    const headers = within(table).getAllByRole('columnheader').map((header) => header.textContent);
    expect(headers).toEqual(['Palvelu', 'Kuvaus', 'Hinta', 'Toiminnot']);
    const rows = within(table).getAllByRole('row');
    expect(rows.length).toBeGreaterThan(1);
    const row = within(table).getByRole('row', { name: /Asennustyö/ });
    expect(within(row).getByText('45,50 €/h')).toBeInTheDocument();
    expect(within(row).getByText('Laitteiden ja tarvikkeiden asennus.')).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Palvelulista' })).not.toBeInTheDocument();

    await user.click(within(row).getByRole('button', { name: 'Lisävalinnat: Asennustyö' }));
    await user.click(screen.getByRole('button', { name: 'Arkistoi palvelu' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Palvelu arkistoitu.');
    expect(within(table).queryByRole('row', { name: /Asennustyö/ })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Näytä'), 'archived');
    const archivedRow = within(screen.getByRole('table', { name: 'Palvelut' })).getByRole('row', { name: /Asennustyö/ });
    expect(within(archivedRow).getByRole('button', { name: 'Lisävalinnat: Asennustyö' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    await user.click(screen.getByRole('button', { name: 'Palauta aktiiviseksi' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Palvelu palautettu aktiiviseksi.');
    await user.selectOptions(screen.getByLabelText('Näytä'), 'active');

    await user.click(screen.getByRole('button', { name: 'Muokkaa: Asennustyö' }));
    expect(screen.getByRole('form', { name: 'Muokkaa palvelua' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Peruuta' }));
    expect(screen.getByRole('heading', { name: 'Asennustyö', level: 2 })).toBeInTheDocument();
  });

  it('opens a service when its row is clicked', async () => {
    stubWide();
    const user = userEvent.setup();
    renderRoute('/palvelut');
    const table = await screen.findByRole('table', { name: 'Palvelut' });
    await user.click(within(within(table).getByRole('row', { name: /Konsultointi/ })).getAllByRole('cell')[0]);
    expect(screen.getByRole('heading', { name: 'Konsultointi', level: 2 })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Palvelulista' })).toBeInTheDocument();
  });
});
