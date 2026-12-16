import { describe, expect, it, vi } from 'vitest';
import type { ReceiptGateway } from '../../src/features/receipts/receiptGateway';
import { describeVisitReceipts, saveReceipt, saveVisitReceipts } from '../../src/features/receipts/receiptSaving';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';
import type { VisitReceipt } from '../../src/types/receipt';

function makeGateway(overrides: Partial<ReceiptGateway> = {}): ReceiptGateway {
  return {
    isPreview: false,
    protectedFieldsEnabled: true,
    loadReceipts: vi.fn(),
    loadClientOptions: vi.fn().mockResolvedValue([]),
    createReceipt: vi.fn().mockResolvedValue({ id: 40 }),
    uploadFile: vi.fn().mockResolvedValue(undefined),
    deleteReceipt: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

const request = { expense_date: '2026-12-01', amount: '4.20', category: 'customer' as const };

describe('saving one receipt', () => {
  it('repeats only an unknown outcome, with the same key', async () => {
    const createReceipt = vi
      .fn()
      .mockRejectedValueOnce(new VisitGatewayError('unknown-outcome'))
      .mockResolvedValueOnce({ id: 41 });
    const gateway = makeGateway({ createReceipt });
    await expect(saveReceipt(gateway, 'key-1', request, null)).resolves.toBe('saved');
    expect(createReceipt.mock.calls).toEqual([
      ['key-1', request],
      ['key-1', request],
    ]);

    const refused = vi.fn().mockRejectedValue(new VisitGatewayError('invalid'));
    await expect(saveReceipt(makeGateway({ createReceipt: refused }), 'key-2', request, null)).rejects.toBeInstanceOf(
      VisitGatewayError,
    );
    expect(refused).toHaveBeenCalledTimes(1);
  });

  it('keeps the receipt when its file cannot be sent twice', async () => {
    const uploadFile = vi.fn().mockRejectedValue(new VisitGatewayError('unavailable'));
    const gateway = makeGateway({ uploadFile });
    const pdf = new File(['%PDF-1.7'], 'kuitti.pdf', { type: 'application/pdf' });
    await expect(saveReceipt(gateway, 'key-3', request, pdf)).resolves.toBe('file-later');
    expect(uploadFile).toHaveBeenCalledTimes(2);
    expect(uploadFile).toHaveBeenCalledWith(40, { blob: pdf, contentType: 'application/pdf' });
  });
});

describe('saving the receipts of a visit', () => {
  it('links every receipt to the visit and goes on after a failure', async () => {
    const createReceipt = vi
      .fn()
      .mockResolvedValueOnce({ id: 50 })
      .mockRejectedValueOnce(new VisitGatewayError('invalid'))
      .mockResolvedValueOnce({ id: 52 });
    const receipts: VisitReceipt[] = [
      { key: 'a', request, file: null },
      { key: 'b', request: { ...request, amount: '1.00' }, file: null },
      { key: 'c', request: { ...request, amount: '2.00' }, file: null },
    ];
    const notice = await saveVisitReceipts(makeGateway({ createReceipt }), 77, receipts);
    expect(createReceipt).toHaveBeenCalledTimes(3);
    for (const call of createReceipt.mock.calls) {
      expect(call[1].visit_id).toBe(77);
    }
    expect(createReceipt.mock.calls[2][0]).toBe('c');
    expect(notice).toBe('2 kuittia tallennettu. Yhtä kuittia ei voitu tallentaa. Lisää se Kuittivarastossa.');
  });

  it('describes the outcome in short Finnish', () => {
    expect(describeVisitReceipts(1, 0, 0)).toBe('Kuitti tallennettu.');
    expect(describeVisitReceipts(2, 1, 0)).toBe('2 kuittia tallennettu. Lisää kuva myöhemmin Kuittivarastossa.');
    expect(describeVisitReceipts(0, 0, 2)).toBe('2 kuittia ei voitu tallentaa. Lisää ne Kuittivarastossa.');
    expect(describeVisitReceipts(0, 0, 0)).toBe('');
  });
});
