import type { ClientCreateRequest, ClientRecord, ClientUpdateRequest } from '../../types/client';
import type { SavedRoute } from '../../types/visit';

/**
 * The only way the client views reach data. Organization scope is fixed by the implementation.
 * Backend counterparts: GET /v1/clients, POST /v1/clients, PATCH /v1/clients/{id} and
 * POST /v1/clients/{id}/archive; the saved trips of a client come from GET
 * /v1/clients/{id}/trips. Listing and restoring archived clients and linked services have no
 * backend endpoint yet, so only the preview implements them.
 */
export interface ClientGateway {
  /** True when nothing is sent to a server. The views say so after a save. */
  readonly isPreview: boolean;
  /** Every client, the archived ones included. */
  loadClients(): Promise<ClientRecord[]>;
  createClient(request: ClientCreateRequest): Promise<{ id: number }>;
  updateClient(clientId: number, changes: ClientUpdateRequest): Promise<void>;
  /** Replaces the linked services of a client, or null when services cannot be linked yet. */
  readonly linkServices: ((clientId: number, serviceIds: number[]) => Promise<void>) | null;
  archiveClient(clientId: number): Promise<void>;
  restoreClient(clientId: number): Promise<void>;
  /** The saved routes that visit the client: its own routes and the user's routes through it. */
  loadClientRoutes(clientId: number): Promise<SavedRoute[]>;
}
