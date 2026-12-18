import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Outlet, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LOAD_ERROR_MESSAGE } from '../../src/features/directory/directoryRules';
import { HomePage } from '../../src/features/home/HomePage';
import type { HomeGateway } from '../../src/features/home/homeGateway';

function TestLayout() {
  return <Outlet context={{ notify: () => {} }} />;
}

function renderHome(gateway: HomeGateway) {
  vi.stubGlobal('matchMedia', () => ({
    matches: false,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  return render(
    <MemoryRouter initialEntries={['/etusivu']}>
      <Routes>
        <Route element={<TestLayout />}>
          <Route path="/etusivu" element={<HomePage gateway={gateway} />} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HomePage with a real data source', () => {
  it('shows a load error and no example figures when the backend fails', async () => {
    const gateway: HomeGateway = { isPreview: false, load: vi.fn().mockRejectedValue(new Error('503')) };

    renderHome(gateway);

    expect(await screen.findByText(LOAD_ERROR_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByText(/Hilma Virtanen/)).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Tänään' })).not.toBeInTheDocument();
  });

  it('loads again from the retry button', async () => {
    const load = vi
      .fn()
      .mockRejectedValueOnce(new Error('503'))
      .mockResolvedValueOnce({ summaryCards: [], upcomingVisits: [], weeklyMetrics: [] });
    const user = userEvent.setup();

    renderHome({ isPreview: false, load });
    await user.click(await screen.findByRole('button', { name: 'Yritä uudelleen' }));

    expect(await screen.findByText('Ei tulevia käyntejä.')).toBeInTheDocument();
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('tells when there are no planned visits to come', async () => {
    const gateway: HomeGateway = {
      isPreview: false,
      load: vi.fn().mockResolvedValue({ summaryCards: [], upcomingVisits: [], weeklyMetrics: [] }),
    };

    renderHome(gateway);

    expect(await screen.findByText('Ei tulevia käyntejä.')).toBeInTheDocument();
  });
});
