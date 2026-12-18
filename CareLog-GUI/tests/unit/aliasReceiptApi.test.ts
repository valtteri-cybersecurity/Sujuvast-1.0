import { afterEach, describe, expect, it, vi } from 'vitest';
import { createHttpAliasReceiptGateway } from '../../src/api/aliasReceiptApi';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('HTTP Alias receipt gateway', () => {
  it('loads paginated active nicknames within the organization', async () => {
    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      expect(new Headers(init?.headers).get('X-Organization-Id')).toBe('7');
      const url = String(input);

      if (url === '/api/v1/alias-clients?after_id=0&limit=50') {
        return Response.json(Array.from({ length: 50 }, (_, index) => ({
          id: index + 1,
          nickname: `Asiakas ${index + 1}`,
          archived: false,
        })));
      }

      if (url === '/api/v1/alias-clients?after_id=50&limit=50') {
        return Response.json([
          { id: 51, nickname: 'Aktiivinen', archived: false },
          { id: 52, nickname: 'Arkistoitu', archived: true },
        ]);
      }

      throw new Error(`Unexpected URL: ${url}`);
    });

    vi.stubGlobal('fetch', fetchMock);
    const options = await createHttpAliasReceiptGateway(7).loadClientOptions();

    expect(options).toHaveLength(51);
    expect(options[50]).toEqual({ id: 51, label: 'Aktiivinen' });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('rejects malformed clients without Business fallback', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json([{ id: 0, nickname: 'Invalid', archived: false }]),
    );
    vi.stubGlobal('fetch', fetchMock);

    await expect(
      createHttpAliasReceiptGateway(7).loadClientOptions(),
    ).rejects.toMatchObject({ kind: 'unavailable' });

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/alias-clients?after_id=0&limit=50',
    ]);
  });

  it('blocks unsupported receipt operations without network requests', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    const gateway = createHttpAliasReceiptGateway(7);
    expect(gateway.protectedFieldsEnabled).toBe(false);

    await expect(gateway.loadReceipts({
      clientId: null, noClient: false, month: null,
    }, null)).rejects.toMatchObject({ kind: 'unavailable' });

    await expect(gateway.createReceipt('test', {
      expense_date: '2026-12-16',
      amount: '1.00',
      category: 'company',
    })).rejects.toMatchObject({ kind: 'unavailable' });

    await expect(gateway.uploadFile(1, {
      blob: new Blob(),
      contentType: 'image/png',
    })).rejects.toMatchObject({ kind: 'unavailable' });

    await expect(gateway.deleteReceipt(1))
      .rejects.toMatchObject({ kind: 'unavailable' });

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
