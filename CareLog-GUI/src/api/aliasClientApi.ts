// HTTP implementation of the alias client gateway. It is connected once authentication
// provides a session and the selected organization. The backend answers 403 until the
// protected storage of the nickname exists.
import type { AliasClientGateway } from '../features/clients/alias/aliasClientGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import type { AliasClientRecord } from '../types/aliasClient';
import { asRows, createOrganizationRequests, isValidId } from './organizationRequests';

/** Only the three fields of the contract are kept, whatever else a response holds. */
function toAliasClientRecord(row: Record<string, unknown>): AliasClientRecord {
  if (!isValidId(row.id) || typeof row.nickname !== 'string' || typeof row.archived !== 'boolean') {
    throw new VisitGatewayError('unavailable');
  }
  return { id: row.id, nickname: row.nickname, archived: row.archived };
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpAliasClientGateway(organizationId: number): AliasClientGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,

    async loadClients() {
      const clients: AliasClientRecord[] = [];
      let afterId = 0;
      while (true) {
        const rows = asRows(await requests.read<unknown>(`/v1/alias-clients?after_id=${afterId}&limit=50`));
        if (rows.length > 50) {
          throw new VisitGatewayError('unavailable');
        }
        for (const row of rows) {
          const client = toAliasClientRecord(row);
          if (client.id <= afterId) {
            throw new VisitGatewayError('unavailable');
          }
          clients.push(client);
          afterId = client.id;
        }
        if (rows.length < 50) {
          break;
        }
      }
      return clients;
    },

    async createClient(nickname: string) {
      const created = await requests.write<unknown>('/v1/alias-clients', 'POST', { nickname });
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

    async updateClient(clientId: number, nickname: string) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(clientId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/alias-clients/${clientId}`, 'PATCH', { nickname });
    },
  };
}
