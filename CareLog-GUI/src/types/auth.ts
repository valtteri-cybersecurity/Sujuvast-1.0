export interface LoginCredentials {
  identifier: string;
  password: string;
}

export interface LoginValidationErrors {
  identifier?: string;
  password?: string;
}

export interface AuthServiceResult {
  status: 'unavailable';
  message: string;
}
