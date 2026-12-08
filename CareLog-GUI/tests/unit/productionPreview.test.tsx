import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { AppRoutes } from '../../src/app/router';

vi.mock('../../src/app/env', () => ({
  isDevPreviewEnabled: () => false,
}));

describe('production preview isolation', () => {
  it('redirects the home route to login when preview is disabled', () => {
    render(
      <MemoryRouter initialEntries={['/etusivu']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <AppRoutes />
      </MemoryRouter>,
    );

    expect(screen.getByRole('heading', { name: 'Tervetuloa!' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Tervetuloa' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('dev-preview-button')).not.toBeInTheDocument();
  });
});
