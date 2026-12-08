import type { AuthServiceResult, LoginCredentials } from '../types/auth';

export interface AuthApi {
  signIn: (credentials: LoginCredentials) => Promise<AuthServiceResult>;
}

export const authApi: AuthApi = {
  async signIn() {
    return {
      status: 'unavailable',
      message: 'Kirjautumispalvelu ei ole vielä yhdistetty taustajärjestelmään.',
    };
  },
};
