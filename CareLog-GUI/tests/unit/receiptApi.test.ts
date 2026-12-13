import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpReceiptGateway, receiptListQuery } from '../../src/api/receiptApi';
import { VisitGatewayError } from '../../src/features/visits/visitGateway';

// Synthetic rows only.
const receiptRow = {
  id: 5,
  expense_date: '2026-12-01',
  amount: '12.50',
  category: 'customer',
  cost_class: 'groceries',
  visit_id: null,
  client_id: 3,
  has_file: true,
  merchant: null,
  notes: null,
};

const pageBody = {
  items: [receiptRow],
  next_after: { expense_date: '2026-12-01', id: 5 },
  totals: { count: 1, sum: '12.50', customer_sum: '12.50', company_sum: '0.00' },
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubCookie(value: string) {
  vi.spyOn(document, 'cookie', 'get').mockReturnValue(value);
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HTTP receipt gateway', () => {
  it('builds the list query from fixed names only', () => {
    expect(receiptListQuery({ clientId: 3, noClient: false, month: '2026-02' }, null)).toBe(
      'client_id=3&date_from=2026-02-01&date_to=2026-02-28&limit=20',
    );
    expect(receiptListQuery({ clientId: null, noClient: true, month: null }, { expenseDate: '2026-12-01', id: 9 })).toBe(
      'no_client=true&after_date=2026-12-01&after_id=9&limit=20',
    );
  });

  it('loads a page with the organization header', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(pageBody));
    vi.stubGlobal('fetch', fetchMock);

    const page = await createHttpReceiptGateway(7).loadReceipts({ clientId: null, noClient: false, month: null }, null);
    expect(page.items[0]).toEqual({
      id: 5,
      expenseDate: '2026-12-01',
      amount: '12.50',
      category: 'customer',
      costClass: 'groceries',
      visitId: null,
      clientId: 3,
      hasFile: true,
      merchant: null,
      notes: null,
    });
    expect(page.next).toEqual({ expenseDate: '2026-12-01', id: 5 });
    expect(page.totals.sum).toBe('12.50');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/receipts?limit=20');
    expect(init.headers).toMatchObject({ 'X-Organization-Id': '7' });
  });

  it('treats a malformed page as unavailable', async () => {
    const bodies: unknown[] = [
      [],
      { ...pageBody, items: [{ ...receiptRow, id: 0 }] },
      { ...pageBody, items: [{ ...receiptRow, category: 'other' }] },
      { ...pageBody, items: [{ ...receiptRow, amount: 12.5 }] },
      { ...pageBody, items: [{ ...receiptRow, cost_class: 'food' }] },
      { ...pageBody, totals: { ...pageBody.totals, count: -1 } },
    ];
    for (const body of bodies) {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(body)));
      await expect(
        createHttpReceiptGateway(7).loadReceipts({ clientId: null, noClient: false, month: null }, null),
      ).rejects.toBeInstanceOf(VisitGatewayError);
    }
  });

  it('sends the idempotency key and the CSRF token when creating', async () => {
    stubCookie('__Host-carelog_csrf=token-1');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 11, created: true }, 201));
    vi.stubGlobal('fetch', fetchMock);

    const created = await createHttpReceiptGateway(7).createReceipt('3f2504e0-4f89-41d3-9a0c-0305e82c3301', {
      expense_date: '2026-12-01',
      amount: '6.00',
      category: 'company',
    });
    expect(created).toEqual({ id: 11 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/receipts');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({
      'X-Organization-Id': '7',
      'X-CSRF-Token': 'token-1',
      'Idempotency-Key': '3f2504e0-4f89-41d3-9a0c-0305e82c3301',
    });
  });

  it('marks a lost answer of a create as unknown outcome', async () => {
    stubCookie('__Host-carelog_csrf=token-1');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: 'x' }, 503)));
    await expect(
      createHttpReceiptGateway(7).createReceipt('key', { expense_date: '2026-12-01', amount: '6.00', category: 'company' }),
    ).rejects.toMatchObject({ kind: 'unknown-outcome' });
  });

  it('uploads the file as the raw body with its type', async () => {
    stubCookie('__Host-carelog_csrf=token-1');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ has_file: true }, 201));
    vi.stubGlobal('fetch', fetchMock);
    const blob = new Blob(['jpeg'], { type: 'image/jpeg' });

    await createHttpReceiptGateway(7).uploadFile(5, { blob, contentType: 'image/jpeg' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/receipts/5/file');
    expect(init.method).toBe('PUT');
    expect(init.body).toBe(blob);
    expect(init.headers).toMatchObject({ 'Content-Type': 'image/jpeg', 'X-CSRF-Token': 'token-1' });
  });

  it('keeps only the id and the name of a client option', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse([
          { id: 3, first_name: 'Testi', last_name: 'Asiakas', phone: '000', archived_at: null },
          { id: 4, first_name: 'Vanha', last_name: 'Asiakas', archived_at: '2026-01-01T00:00:00' },
        ]),
      ),
    );
    await expect(createHttpReceiptGateway(7).loadClientOptions()).resolves.toEqual([{ id: 3, label: 'Testi Asiakas' }]);
  });
});
