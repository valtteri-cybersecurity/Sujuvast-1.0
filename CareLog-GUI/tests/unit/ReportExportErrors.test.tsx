import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ReportExport } from '../../src/features/reports/ReportExport';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';

const period = { from: '2026-11-01', to: '2026-11-30' };

describe('Vie Exceliin errors', () => {
  it('asks to remove the limit when a limited report is refused', async () => {
    const exportReport = vi.fn().mockRejectedValue(new VisitGatewayError('invalid'));
    const user = userEvent.setup();
    render(<ReportExport exportReport={exportReport} query={{ ...period, clientId: 4, serviceId: null }} />);

    await user.click(screen.getByRole('button', { name: 'Vie Exceliin' }));

    expect(
      await screen.findByText('Excel-vienti koskee koko organisaatiota. Poista asiakas- ja palvelurajaus ennen vientiä.'),
    ).toBeInTheDocument();
  });

  it('gives the general error for a refused report without a limit and claims no file', async () => {
    const exportReport = vi.fn().mockRejectedValue(new VisitGatewayError('invalid'));
    const user = userEvent.setup();
    render(<ReportExport exportReport={exportReport} query={{ ...period, clientId: null, serviceId: null }} />);

    await user.click(screen.getByRole('button', { name: 'Vie Exceliin' }));

    expect(await screen.findByText('Excel-tiedoston muodostaminen epäonnistui. Yritä uudelleen.')).toBeInTheDocument();
    expect(screen.queryByText(/muodostettiin/)).not.toBeInTheDocument();
  });
});
