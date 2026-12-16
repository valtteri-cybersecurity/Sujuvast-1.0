import { describe, expect, it, vi } from 'vitest';
import { ApiError, apiClient, apiDownload } from '../../src/api/client';

function refusedResponse() {
  const cancelled = vi.fn();
  const body = new ReadableStream({ cancel: cancelled });
  vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(body, { status: 403 }));
  return cancelled;
}

describe('the body of an error answer', () => {
  it('is released by a read', async () => {
    const cancelled = refusedResponse();
    await expect(apiClient('/v1/alias-clients')).rejects.toBeInstanceOf(ApiError);
    expect(cancelled).toHaveBeenCalledTimes(1);
  });

  it('is released by a download', async () => {
    const cancelled = refusedResponse();
    await expect(apiDownload('/v1/reports/export')).rejects.toMatchObject({ status: 403 });
    expect(cancelled).toHaveBeenCalledTimes(1);
  });
});
