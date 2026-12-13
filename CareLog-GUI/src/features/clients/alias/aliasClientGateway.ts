import type { AliasClientRecord } from '../../../types/aliasClient';

/**
 * The only way the alias client views reach data. Organization scope is fixed by the
 * implementation. Backend counterparts: GET and POST /v1/alias-clients and
 * PATCH /v1/alias-clients/{id}. Archiving is not offered while an archived client cannot be
 * restored.
 */
export interface AliasClientGateway {
  /** True when nothing is sent to a server. The views say so after a save. */
  readonly isPreview: boolean;
  loadClients(): Promise<AliasClientRecord[]>;
  createClient(nickname: string): Promise<{ id: number }>;
  updateClient(clientId: number, nickname: string): Promise<void>;
}
