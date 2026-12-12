const API_BASE_PATH = '/api';

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super('Palvelupyyntö epäonnistui. Yritä myöhemmin uudelleen.');
    this.name = 'ApiError';
    this.status = status;
  }
}

export async function apiClient<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (!path.startsWith('/')) {
    throw new Error('API-polun on alettava kauttaviivalla.');
  }

  const response = await fetch(`${API_BASE_PATH}${path}`, {
    ...init,
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      ...init.headers,
    },
  });

  if (!response.ok) {
    throw new ApiError(response.status);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

/** Downloads a file. The response body is returned as it is, never parsed. */
export async function apiDownload(path: string, init: RequestInit = {}): Promise<Blob> {
  if (!path.startsWith('/')) {
    throw new Error('API-polun on alettava kauttaviivalla.');
  }

  const response = await fetch(`${API_BASE_PATH}${path}`, {
    ...init,
    credentials: 'same-origin',
  });

  if (!response.ok) {
    throw new ApiError(response.status);
  }

  return response.blob();
}
