import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpClientGateway } from '../../src/api/clientApi';
import { createHttpServiceGateway } from '../../src/api/serviceApi';
import { ClientsPage } from '../../src/features/clients/ClientsPage';
import { ServicesPage } from '../../src/features/services/ServicesPage';
import {
  CHANGE_UNCONFIRMED_MESSAGE,
  CLIENT_UNCONFIRMED_MESSAGE,
  LOAD_ERROR_MESSAGE,
  PREVIEW_SAVE_NOTICE,
  SAVE_ERROR_MESSAGE,
  SERVICE_UNCONFIRMED_MESSAGE,
} from '../../src/features/directory/directoryRules';

// Synthetic rows only; no real person is named.
const clientRow = {
  id: 4,
  first_name: 'Testi',
  last_name: 'Asiakas',
  phone: null,
  email: null,
  street_address: null,
  postal_code: null,
  city: null,
};
const serviceRow = { id: 2, name: 'Esimerkkipalvelu', description: null, default_hourly_rate: '32.00' };

function stubWideScreen() {
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function renderClients(route: string) {
  const clientGateway = createHttpClientGateway(1);
  const serviceGateway = createHttpServiceGateway(1);
  return render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route
          path="/asiakkaat/*"
          element={<ClientsPage clientGateway={clientGateway} serviceGateway={serviceGateway} />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Asiakkaat with the HTTP gateways', () => {
  it('saves a new client with one POST, offers no service links and adds no preview notice', async () => {
    stubWideScreen();
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    const clients: unknown[] = [];
    const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
      if (url === '/api/v1/clients' && init.method === 'POST') {
        clients.push({ ...clientRow, id: 9, first_name: 'Uusi', last_name: 'Esimerkki' });
        return jsonResponse({ id: 9 }, 201);
      }
      if (url === '/api/v1/clients') {
        return jsonResponse(clients);
      }
      if (url === '/api/v1/services') {
        return jsonResponse([serviceRow]);
      }
      if (url === '/api/v1/clients/9/trips') {
        return jsonResponse([]);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    renderClients('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    expect(screen.queryByText('Palvelut', { selector: 'legend' })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText(/Etunimi/), 'Uusi');
    await user.type(screen.getByLabelText(/Sukunimi/), 'Esimerkki');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByText('Asiakas tallennettu.')).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(PREVIEW_SAVE_NOTICE))).not.toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter((call) => call[1].method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/clients');
  });

  it('shows a load error, never preview clients, when the backend fails', async () => {
    stubWideScreen();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 503 })));

    renderClients('/asiakkaat');

    expect(await screen.findByText(LOAD_ERROR_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText('Aino Esimerkki')).not.toBeInTheDocument();
  });

  it('offers no archive actions or archived list, which the backend cannot undo or show', async () => {
    stubWideScreen();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === '/api/v1/services') {
          return jsonResponse([serviceRow]);
        }
        if (url === '/api/v1/clients/4/trips') {
          return jsonResponse([]);
        }
        return jsonResponse([clientRow]);
      }),
    );

    renderClients('/asiakkaat/4');

    expect(await screen.findByRole('heading', { name: 'Testi Asiakas', level: 2 })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Lisävalinnat' })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Arkistoidut' })).not.toBeInTheDocument();
  });

  it('offers no service archive actions with the HTTP gateway', async () => {
    stubWideScreen();
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => jsonResponse([serviceRow])));

    render(
      <MemoryRouter initialEntries={['/palvelut']}>
        <Routes>
          <Route path="/palvelut/*" element={<ServicesPage gateway={createHttpServiceGateway(1)} />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findAllByText('Esimerkkipalvelu')).not.toHaveLength(0);
    expect(screen.queryByRole('button', { name: /Lisävalinnat/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Arkistoidut' })).not.toBeInTheDocument();
  });

  it('shows an empty list when the organization has no clients', async () => {
    stubWideScreen();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === '/api/v1/services') {
          return jsonResponse([serviceRow]);
        }
        return jsonResponse([]);
      }),
    );

    renderClients('/asiakkaat');

    expect(await screen.findByRole('navigation', { name: 'Asiakaslista' })).toBeInTheDocument();
    expect(screen.queryByText(LOAD_ERROR_MESSAGE)).not.toBeInTheDocument();
  });

  it('does not report an unconfirmed save as saved, asks to check the list and loads it again', async () => {
    stubWideScreen();
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
      if (init.method === 'POST') {
        return new Response(null, { status: 503 });
      }
      if (url === '/api/v1/services') {
        return jsonResponse([serviceRow]);
      }
      return jsonResponse([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    renderClients('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    await user.type(screen.getByLabelText(/Etunimi/), 'Uusi');
    await user.type(screen.getByLabelText(/Sukunimi/), 'Esimerkki');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByText(CLIENT_UNCONFIRMED_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText(SAVE_ERROR_MESSAGE)).not.toBeInTheDocument();
    expect(screen.queryByText('Asiakas tallennettu.')).not.toBeInTheDocument();
    // The POST is sent once and never again by itself; the list is loaded once more.
    const posts = fetchMock.mock.calls.filter((call) => call[1].method === 'POST');
    expect(posts).toHaveLength(1);
    const listLoads = fetchMock.mock.calls.filter((call) => call[0] === '/api/v1/clients' && !call[1].method);
    expect(listLoads).toHaveLength(2);
    // The typed details stay in the form.
    expect(screen.getByLabelText(/Etunimi/)).toHaveValue('Uusi');
  });

  it('warns of a duplicate only for a new service, not for an unconfirmed change', async () => {
    stubWideScreen();
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      if (init.method === 'POST' || init.method === 'PATCH') {
        return new Response(null, { status: 503 });
      }
      return jsonResponse([serviceRow]);
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    const view = render(
      <MemoryRouter initialEntries={['/palvelut/uusi']}>
        <Routes>
          <Route path="/palvelut/*" element={<ServicesPage gateway={createHttpServiceGateway(1)} />} />
        </Routes>
      </MemoryRouter>,
    );
    const name = await screen.findByLabelText(/Palvelun nimi/);
    await user.type(name, 'Uusi palvelu');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));
    expect(await screen.findByText(SERVICE_UNCONFIRMED_MESSAGE)).toBeInTheDocument();
    view.unmount();

    render(
      <MemoryRouter initialEntries={['/palvelut/2/muokkaa']}>
        <Routes>
          <Route path="/palvelut/*" element={<ServicesPage gateway={createHttpServiceGateway(1)} />} />
        </Routes>
      </MemoryRouter>,
    );
    await screen.findByRole('form', { name: 'Muokkaa palvelua' });
    await user.click(screen.getByRole('button', { name: 'Tallenna muutokset' }));
    expect(await screen.findByText(CHANGE_UNCONFIRMED_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText(SERVICE_UNCONFIRMED_MESSAGE)).not.toBeInTheDocument();
  });

  it('gives the plain retry message when the backend refuses the details', async () => {
    stubWideScreen();
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        if (init.method === 'POST') {
          return new Response(null, { status: 422 });
        }
        if (url === '/api/v1/services') {
          return jsonResponse([serviceRow]);
        }
        return jsonResponse([]);
      }),
    );
    const user = userEvent.setup();

    renderClients('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    await user.type(screen.getByLabelText(/Etunimi/), 'Uusi');
    await user.type(screen.getByLabelText(/Sukunimi/), 'Esimerkki');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByText(SAVE_ERROR_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText(CLIENT_UNCONFIRMED_MESSAGE)).not.toBeInTheDocument();
  });
});
