import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpClientGateway } from '../../src/api/clientApi';
import { createHttpServiceGateway } from '../../src/api/serviceApi';
import { ClientsPage } from '../../src/features/clients/ClientsPage';
import {
  LOAD_ERROR_MESSAGE,
  PREVIEW_SAVE_NOTICE,
  SAVE_ERROR_MESSAGE,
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

  it('does not report an unconfirmed save as saved', async () => {
    stubWideScreen();
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        if (init.method === 'POST') {
          return new Response(null, { status: 502 });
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
    expect(screen.queryByText('Asiakas tallennettu.')).not.toBeInTheDocument();
  });
});
