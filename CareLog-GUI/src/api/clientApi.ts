// HTTP implementation of the client gateway. It is connected once authentication
// provides a session and the selected organization.
import type { ClientGateway } from '../features/clients/clientGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import type { ClientCreateRequest, ClientRecord, ClientUpdateRequest } from '../types/client';
import { asRows, createOrganizationRequests, isValidId } from './organizationRequests';
import { loadClientTrips } from './visitApi';

function optionalText(row: Record<string, unknown>, field: string): string | null {
  const value = row[field];
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

/**
 * The backend lists only active clients and keeps no linked services yet, so every client
 * loaded here is active and has no linked services.
 */
function toClientRecord(row: Record<string, unknown>): ClientRecord {
  if (!isValidId(row.id) || typeof row.first_name !== 'string' || typeof row.last_name !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  return {
    id: row.id,
    firstName: row.first_name,
    lastName: row.last_name,
    phone: optionalText(row, 'phone'),
    email: optionalText(row, 'email'),
    streetAddress: optionalText(row, 'street_address'),
    postalCode: optionalText(row, 'postal_code'),
    city: optionalText(row, 'city'),
    archived: false,
    serviceIds: [],
  };
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpClientGateway(organizationId: number): ClientGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,

    async loadClients() {
      const rows = asRows(await requests.read<unknown>('/v1/clients'));
      const clients: ClientRecord[] = [];
      for (const row of rows) {
        clients.push(toClientRecord(row));
      }
      return clients;
    },

    async createClient(request: ClientCreateRequest) {
      const created = await requests.write<unknown>('/v1/clients', 'POST', request);
      // A save without a returned id cannot be confirmed.
      let id: unknown = null;
      if (typeof created === 'object' && created !== null && !Array.isArray(created)) {
        id = (created as Record<string, unknown>).id;
      }
      if (!isValidId(id)) {
        throw new VisitGatewayError('unknown-outcome');
      }
      return { id };
    },

    async updateClient(clientId: number, changes: ClientUpdateRequest) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(clientId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/clients/${clientId}`, 'PATCH', changes);
    },

    // The backend keeps no linked services of a client yet.
    linkServices: null,

    async archiveClient(clientId: number) {
      if (!isValidId(clientId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/clients/${clientId}/archive`, 'POST', undefined);
    },

    // The backend can neither list nor restore an archived client yet. Nothing is sent.
    async restoreClient() {
      throw new VisitGatewayError('unavailable');
    },

    async loadClientRoutes(clientId: number) {
      return loadClientTrips(requests, clientId);
    },
  };
}
