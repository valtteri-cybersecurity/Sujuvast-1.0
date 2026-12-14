import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, ApiTimeoutError, apiClient, apiDownload, onUnauthorized } from '../../src/api/client';
import { createOrganizationRequests, errorKind } from '../../src/api/organizationRequests';

// A fetch that never answers until its signal aborts it.
function hangingFetch() {
  return vi.fn(
    (_url: string, init: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      }),
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('API client', () => {
  it('gives up a request that gets no answer in time', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', hangingFetch());

    const pending = apiClient('/v1/services', { timeoutMs: 1000 });
    const check = expect(pending).rejects.toBeInstanceOf(ApiTimeoutError);
    await vi.advanceTimersByTimeAsync(1000);
    await check;
  });

  it('has a default time limit for reads and downloads', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', hangingFetch());

    const read = apiClient('/v1/services');
    const readCheck = expect(read).rejects.toBeInstanceOf(ApiTimeoutError);
    await vi.advanceTimersByTimeAsync(15000);
    await readCheck;

    const download = apiDownload('/v1/reports/export');
    const downloadCheck = expect(download).rejects.toBeInstanceOf(ApiTimeoutError);
    await vi.advanceTimersByTimeAsync(60000);
    await downloadCheck;
  });

  it('lets the caller cancel a request', async () => {
    vi.stubGlobal('fetch', hangingFetch());
    const controller = new AbortController();
    const pending = apiClient('/v1/services', { signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.not.toBeInstanceOf(ApiTimeoutError);
  });

  it('marks a timed-out write as an unknown outcome and a read as unavailable', () => {
    expect(errorKind(new ApiTimeoutError(), true)).toBe('unknown-outcome');
    expect(errorKind(new ApiTimeoutError(), false)).toBe('unavailable');
  });

  it('shows no server error text', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('psycopg error: secret', { status: 500 })));
    const error = await apiClient('/v1/services').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as Error).message).not.toContain('psycopg');
  });

  it('refuses an address that leaves the API', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    await expect(apiClient('//evil.example/v1')).rejects.toThrow();
    await expect(apiClient('v1/services')).rejects.toThrow();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('reports an ended session on a 401 of a business request only', async () => {
    const listener = vi.fn();
    const stop = onUnauthorized(listener);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 401 })));

    await expect(createOrganizationRequests(2).read('/v1/services')).rejects.toThrow();
    expect(listener).toHaveBeenCalledTimes(1);

    // A refused sign-in is a 401 of its own and never ends a session.
    await expect(apiClient('/v1/auth/login', { method: 'POST' })).rejects.toThrow();
    await expect(apiClient('/v1/auth/session')).rejects.toThrow();
    expect(listener).toHaveBeenCalledTimes(1);

    stop();
    await expect(apiClient('/v1/services')).rejects.toThrow();
    expect(listener).toHaveBeenCalledTimes(1);
  });
});
