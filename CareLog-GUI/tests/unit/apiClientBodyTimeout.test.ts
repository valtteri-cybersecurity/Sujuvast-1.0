import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiTimeoutError, apiClient, apiDownload } from '../../src/api/client';

function waitForAbort<T>(signal: AbortSignal | null | undefined): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    void resolve;

    if (!signal) {
      reject(new Error('Missing abort signal'));
      return;
    }

    const abort = () => reject(new DOMException('aborted', 'AbortError'));

    if (signal.aborted) {
      abort();
    } else {
      signal.addEventListener('abort', abort, { once: true });
    }
  });
}

function mockSlowBody(kind: 'json' | 'blob') {
  const response = new Response('');
  let signal: AbortSignal | null | undefined;

  const readBody = kind === 'json'
    ? vi.spyOn(response, 'json').mockImplementation(
        () => waitForAbort<unknown>(signal),
      )
    : vi.spyOn(response, 'blob').mockImplementation(
        () => waitForAbort<Blob>(signal),
      );

  vi.stubGlobal('fetch', vi.fn<typeof fetch>(async (input, init) => {
    expect(String(input)).toContain('/api/');
    signal = init?.signal;
    return response;
  }));

  return readBody;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('HTTP response body timeouts', () => {
  it('times out while reading a JSON response body', async () => {
    vi.useFakeTimers();
    const readBody = mockSlowBody('json');

    const pending = apiClient('/v1/services', { timeoutMs: 1000 });
    const check = expect(pending).rejects.toBeInstanceOf(ApiTimeoutError);

    await vi.advanceTimersByTimeAsync(0);
    expect(readBody).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    await check;
  });

  it('times out while reading a file response body', async () => {
    vi.useFakeTimers();
    const readBody = mockSlowBody('blob');

    const pending = apiDownload('/v1/reports/export', { timeoutMs: 1000 });
    const check = expect(pending).rejects.toBeInstanceOf(ApiTimeoutError);

    await vi.advanceTimersByTimeAsync(0);
    expect(readBody).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    await check;
  });

  it('allows cancellation after response headers arrive', async () => {
    vi.useFakeTimers();
    const readBody = mockSlowBody('json');
    const controller = new AbortController();

    const pending = apiClient('/v1/services', {
      signal: controller.signal,
    });

    const check = expect(pending).rejects.toMatchObject({
      name: 'AbortError',
    });

    await vi.advanceTimersByTimeAsync(0);
    expect(readBody).toHaveBeenCalledTimes(1);

    controller.abort();
    await check;
  });
});
