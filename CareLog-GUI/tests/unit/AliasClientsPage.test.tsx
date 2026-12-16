import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasClientGateway } from '../../src/api/aliasClientApi';
import { isBusinessPreviewEnabled } from '../../src/app/clientProfile';
import { AppRoutes } from '../../src/app/router';
import { AliasClientsPage } from '../../src/features/clients/alias/AliasClientsPage';
import { NICKNAME_RESERVED_MESSAGE } from '../../src/features/clients/alias/aliasRules';
import {
  CLIENT_UNCONFIRMED_MESSAGE,
  LOAD_ERROR_MESSAGE,
} from '../../src/features/directory/directoryRules';

// Synthetic rows only; no real person is named.
const PERSON_FIELDS = /Etunimi|Sukunimi|Puhelin|Sähköposti|Katuosoite|Postinumero|Postitoimipaikka/;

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

function renderHttp(route: string) {
  const gateway = createHttpAliasClientGateway(1);
  return render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/asiakkaat/*" element={<AliasClientsPage gateway={gateway} />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  stubWideScreen();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Asiakkaat of Sujuvast 1.0', () => {
  it('is the client page of the preview and asks for a nickname only', async () => {
    vi.stubEnv('VITE_BUSINESS_PREVIEW', '');
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/asiakkaat']}>
        <AppRoutes />
      </MemoryRouter>,
    );

    const list = await screen.findByRole('navigation', { name: 'Asiakaslista' });
    expect(within(list).getByRole('link', { name: 'Pikku Pihlaja' })).toBeInTheDocument();
    expect(within(list).queryByRole('link', { name: 'Aino Esimerkki' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Uusi asiakas' }));
    expect(screen.getByLabelText(/Kutsumanimi/)).toBeInTheDocument();
    expect(screen.queryByLabelText(PERSON_FIELDS)).not.toBeInTheDocument();
  });

  it('never enables the business views in a production build', () => {
    vi.stubEnv('VITE_BUSINESS_PREVIEW', 'true');
    vi.stubEnv('PROD', true);

    expect(isBusinessPreviewEnabled()).toBe(false);
  });

  it('sends only the nickname and keeps only the fields of the contract', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    const clients: unknown[] = [];
    const fetchMock = vi.fn(async (url: string, init: RequestInit) => {
      if (init.method === 'POST') {
        clients.push({ id: 9, nickname: 'Omena', archived: false, first_name: 'Vuotanut' });
        return jsonResponse({ id: 9 }, 201);
      }
      if (url.startsWith('/api/v1/alias-clients?')) {
        return jsonResponse(clients);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    renderHttp('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    await user.type(screen.getByLabelText(/Kutsumanimi/), '  Omena ');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByText('Asiakas tallennettu.')).toBeInTheDocument();
    expect(screen.queryByText('Vuotanut')).not.toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter((call) => call[1].method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0][0]).toBe('/api/v1/alias-clients');
    expect(posts[0][1].body).toBe(JSON.stringify({ nickname: 'Omena' }));
  });

  it('loads clients after the first bounded page so they remain searchable', async () => {
    const clients: { id: number; nickname: string; archived: boolean }[] = [];
    for (let id = 1; id <= 51; id += 1) {
      clients.push({ id, nickname: `Asiakas ${id}`, archived: false });
    }
    const fetchMock = vi.fn(async (url: string) => {
      const request = new URL(url, 'http://localhost');
      const afterId = Number(request.searchParams.get('after_id'));
      const page = clients.filter((client) => client.id > afterId).slice(0, 50);
      return jsonResponse(page);
    });
    vi.stubGlobal('fetch', fetchMock);

    renderHttp('/asiakkaat');

    const list = await screen.findByRole('navigation', { name: 'Asiakaslista' });
    expect(within(list).getByRole('link', { name: 'Asiakas 51' })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toContain('after_id=50');
  });

  it('refuses a page that does not advance the client cursor', async () => {
    const repeated = { id: 1, nickname: 'Toistuva', archived: false };
    const page: { id: number; nickname: string; archived: boolean }[] = [];
    for (let index = 0; index < 50; index += 1) {
      page.push(repeated);
    }
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(page)));

    renderHttp('/asiakkaat');

    expect(await screen.findByText(LOAD_ERROR_MESSAGE)).toBeInTheDocument();
  });

  it('sends nothing when the nickname is refused', async () => {
    const fetchMock = vi.fn(async () => jsonResponse([]));
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    renderHttp('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    await user.type(screen.getByLabelText(/Kutsumanimi/), 'Koti');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(screen.getByText(NICKNAME_RESERVED_MESSAGE)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('shows a load error when the profile is not available', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 403 })));

    renderHttp('/asiakkaat');

    expect(await screen.findByText(LOAD_ERROR_MESSAGE)).toBeInTheDocument();
  });

  it('does not report an unconfirmed save as saved and never resends it', async () => {
    vi.spyOn(document, 'cookie', 'get').mockReturnValue('__Host-carelog_csrf=token-value');
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      if (init.method === 'POST') {
        return new Response(null, { status: 503 });
      }
      return jsonResponse([]);
    });
    vi.stubGlobal('fetch', fetchMock);
    const user = userEvent.setup();

    renderHttp('/asiakkaat/uusi');
    await screen.findByRole('form', { name: 'Uusi asiakas' });
    await user.type(screen.getByLabelText(/Kutsumanimi/), 'Omena');
    await user.click(screen.getByRole('button', { name: 'Tallenna' }));

    expect(await screen.findByText(CLIENT_UNCONFIRMED_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText('Asiakas tallennettu.')).not.toBeInTheDocument();
    const posts = fetchMock.mock.calls.filter((call) => call[1].method === 'POST');
    expect(posts).toHaveLength(1);
    expect(screen.getByLabelText(/Kutsumanimi/)).toHaveValue('Omena');
  });
});
