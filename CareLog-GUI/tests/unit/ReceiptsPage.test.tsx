import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { RECEIPT_SAVED_MESSAGE, ReceiptsPage } from '../../src/features/receipts/ReceiptsPage';
import type { ReceiptGateway } from '../../src/features/receipts/receiptGateway';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import type { ReceiptPage } from '../../src/types/receipt';

const page: ReceiptPage = {
  items: [
    {
      id: 2,
      expenseDate: '2026-12-02',
      amount: '18.40',
      category: 'customer',
      costClass: null,
      visitId: null,
      clientId: 1,
      hasFile: true,
      merchant: null,
      notes: null,
    },
  ],
  next: null,
  totals: { count: 1, sum: '18.40', customerSum: '18.40', companySum: '0.00' },
};

function makeGateway(overrides: Partial<ReceiptGateway> = {}): ReceiptGateway {
  return {
    isPreview: false,
    protectedFieldsEnabled: false,
    loadReceipts: vi.fn().mockResolvedValue(page),
    loadClientOptions: vi.fn().mockResolvedValue([{ id: 1, label: 'Aino' }]),
    createReceipt: vi.fn().mockResolvedValue({ id: 3 }),
    uploadFile: vi.fn().mockResolvedValue(undefined),
    deleteReceipt: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

describe('Kuittivarasto', () => {
  it('shows the count, the sum and the rows with a paperclip', async () => {
    // Testing Library collapses every whitespace of the DOM text, the no-break space of the
    // euro format included, into one plain space before it compares.
    render(<ReceiptsPage gateway={makeGateway()} />);
    expect(await screen.findByText('1 kuitti · 18,40 €')).toBeInTheDocument();
    expect(screen.getByText('2.12.2026')).toBeInTheDocument();
    expect(screen.getByLabelText('Kuva liitetty')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Lisää kuitti' })).toBeInTheDocument();
  });

  it('filters by client and by nothing else from the user', async () => {
    const gateway = makeGateway();
    render(<ReceiptsPage gateway={gateway} />);
    await screen.findByText('1 kuitti · 18,40 €');
    await userEvent.selectOptions(screen.getByLabelText('Asiakas'), 'Ilman asiakasta');
    await waitFor(() =>
      expect(gateway.loadReceipts).toHaveBeenLastCalledWith({ clientId: null, noClient: true, month: null }, null),
    );
  });

  it('hides merchant, notes and files while the protection is off', async () => {
    render(<ReceiptsPage gateway={makeGateway()} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Lisää kuitti' }));
    expect(screen.queryByLabelText('Ostopaikka')).not.toBeInTheDocument();
    expect(screen.queryByText('Kuvaa kuitti')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Summa (€)')).toBeInTheDocument();
  });

  it('shows merchant and the file actions when the protection is on', async () => {
    render(<ReceiptsPage gateway={makeGateway({ protectedFieldsEnabled: true })} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Lisää kuitti' }));
    expect(screen.getByLabelText('Ostopaikka')).toBeInTheDocument();
    expect(screen.getByText('Kuvaa kuitti')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Tallenna ilman liitettä' })).toBeInTheDocument();
  });

  it('saves a receipt and repeats an unknown outcome once with the same key', async () => {
    const createReceipt = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unknown-outcome'))
      .mockResolvedValueOnce({ id: 3 });
    const gateway = makeGateway({ createReceipt });
    render(<ReceiptsPage gateway={gateway} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Lisää kuitti' }));
    await userEvent.type(screen.getByLabelText('Summa (€)'), '6,00');
    await userEvent.click(screen.getByRole('button', { name: 'Tallenna kuitti' }));

    expect(await screen.findByText(RECEIPT_SAVED_MESSAGE)).toBeInTheDocument();
    expect(createReceipt).toHaveBeenCalledTimes(2);
    const firstKey = createReceipt.mock.calls[0][0];
    expect(createReceipt.mock.calls[1][0]).toBe(firstKey);
    expect(createReceipt.mock.calls[0][1]).toMatchObject({ amount: '6.00', category: 'company' });
  });

  it('does not repeat a refused save', async () => {
    const createReceipt = vi.fn().mockRejectedValue(new VisitGatewayError('invalid'));
    render(<ReceiptsPage gateway={makeGateway({ createReceipt })} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Lisää kuitti' }));
    await userEvent.type(screen.getByLabelText('Summa (€)'), '6,00');
    await userEvent.click(screen.getByRole('button', { name: 'Tallenna kuitti' }));
    expect(await screen.findByText('Kuittia ei voitu tallentaa. Yritä uudelleen.')).toBeInTheDocument();
    expect(createReceipt).toHaveBeenCalledTimes(1);
  });

  it('shows a field error for a bad amount without saving', async () => {
    const gateway = makeGateway();
    render(<ReceiptsPage gateway={gateway} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Lisää kuitti' }));
    await userEvent.type(screen.getByLabelText('Summa (€)'), '1,234');
    await userEvent.click(screen.getByRole('button', { name: 'Tallenna kuitti' }));
    expect(screen.getByText('Anna summa, esimerkiksi 12,50.')).toBeInTheDocument();
    expect(gateway.createReceipt).not.toHaveBeenCalled();
  });
});
