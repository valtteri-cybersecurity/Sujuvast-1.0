import { describe, expect, it, vi } from 'vitest';
import { scaledSize } from '../../src/features/receipts/receiptImage';
import {
  buildReceiptRequest,
  emptyDraft,
  formatDay,
  formatEuros,
  isIsoDate,
  monthRange,
  parseAmount,
} from '../../src/features/receipts/receiptRules';

describe('receipt amounts', () => {
  it('accepts a decimal comma or point and gives two decimals', () => {
    expect(parseAmount('12,50')).toBe('12.50');
    expect(parseAmount('12.5')).toBe('12.50');
    expect(parseAmount(' 7 ')).toBe('7.00');
    expect(parseAmount('0,01')).toBe('0.01');
    expect(parseAmount('99999999,99')).toBe('99999999.99');
  });

  it('refuses anything that is not a plain positive amount', () => {
    for (const text of ['', '0', '0,00', '-1', '1,234', '1.2.3', '1 000', '12,', ',5', 'abc', '1e3', '100000000']) {
      expect(parseAmount(text)).toBeNull();
    }
  });

  it('formats euros and days the Finnish way', () => {
    expect(formatEuros('12.50')).toBe('12,50\u00a0€');
    expect(formatEuros('1234567.00')).toBe('1\u00a0234\u00a0567,00\u00a0€');
    expect(formatDay('2026-12-01')).toBe('1.12.2026');
  });
});

describe('receipt dates', () => {
  it('knows the days of a month', () => {
    expect(monthRange('2026-02')).toEqual({ from: '2026-02-01', to: '2026-02-28' });
    expect(monthRange('2028-02')).toEqual({ from: '2028-02-01', to: '2028-02-29' });
    expect(monthRange('2026-13')).toBeNull();
    expect(isIsoDate('2026-12-31')).toBe(true);
    expect(isIsoDate('2026-11-31')).toBe(false);
    expect(isIsoDate('2026-1-01')).toBe(false);
    expect(isIsoDate('+026-12-01')).toBe(false);
  });
});

describe('receipt request', () => {
  it('builds the request of a company cost', () => {
    const draft = { ...emptyDraft(new Date(2026, 11, 3)), amount: '6,00' };
    const built = buildReceiptRequest(draft, false);
    expect(built.errors).toEqual({});
    expect(built.request).toEqual({ expense_date: '2026-12-03', amount: '6.00', category: 'company' });
  });

  it('needs a client or a visit for a customer purchase', () => {
    const draft = { ...emptyDraft(), amount: '5', category: 'customer' as const };
    expect(buildReceiptRequest(draft, false).errors.clientId).toBe('Valitse asiakas.');
    const withClient = buildReceiptRequest({ ...draft, clientId: 4 }, false);
    expect(withClient.request?.client_id).toBe(4);
    const withVisit = buildReceiptRequest({ ...draft, visitId: 9, clientId: 4 }, false);
    // The client of a visit comes from the visit: never both
    expect(withVisit.request?.visit_id).toBe(9);
    expect(withVisit.request?.client_id).toBeUndefined();
  });

  it('never sends merchant or notes while the protection is off', () => {
    const draft = { ...emptyDraft(), amount: '5', merchant: 'Apteekki', notes: 'Lääke' };
    const off = buildReceiptRequest(draft, false).request;
    expect(off?.merchant).toBeUndefined();
    expect(off?.notes).toBeUndefined();
    const on = buildReceiptRequest(draft, true).request;
    expect(on?.merchant).toBe('Apteekki');
    expect(on?.notes).toBe('Lääke');
  });

  it('refuses too long protected texts', () => {
    const draft = { ...emptyDraft(), amount: '5', merchant: 'x'.repeat(121), notes: 'y'.repeat(501) };
    const built = buildReceiptRequest(draft, true);
    expect(built.request).toBeNull();
    expect(built.errors.merchant).toBeDefined();
    expect(built.errors.notes).toBeDefined();
  });
});

describe('camera photo size', () => {
  it('keeps the longer side at most 2048 px', () => {
    expect(scaledSize(4000, 3000)).toEqual({ width: 2048, height: 1536 });
    expect(scaledSize(1000, 4096)).toEqual({ width: 500, height: 2048 });
    expect(scaledSize(800, 600)).toEqual({ width: 800, height: 600 });
  });
});

describe('camera photo orientation', () => {
  it('decodes with the EXIF orientation applied before the EXIF data is dropped', async () => {
    const { prepareReceiptUpload } = await import('../../src/features/receipts/receiptImage');
    const close = vi.fn();
    const createImageBitmap = vi.fn().mockResolvedValue({ width: 3000, height: 4000, close });
    vi.stubGlobal('createImageBitmap', createImageBitmap);
    const drawImage = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (callback) {
      callback(new Blob(['jpeg'], { type: 'image/jpeg' }));
    });

    const upload = await prepareReceiptUpload(new File(['x'], 'kuva.jpg', { type: 'image/jpeg' }));
    expect(createImageBitmap.mock.calls[0][1]).toEqual({ imageOrientation: 'from-image' });
    expect(drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, 1536, 2048);
    expect(upload.contentType).toBe('image/jpeg');
    expect(close).toHaveBeenCalled();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
});
