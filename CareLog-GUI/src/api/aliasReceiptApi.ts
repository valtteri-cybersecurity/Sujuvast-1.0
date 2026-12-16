import type { ReceiptGateway } from '../features/receipts/receiptGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { createHttpAliasClientGateway } from './aliasClientApi';

function unsupported(): never {
  throw new VisitGatewayError('unavailable');
}

/** Alias receipt operations require a verified backend profile contract. */
export function createHttpAliasReceiptGateway(organizationId: number): ReceiptGateway {
  const clients = createHttpAliasClientGateway(organizationId);

  return {
    isPreview: false,
    protectedFieldsEnabled: false,

    async loadClientOptions() {
      const records = await clients.loadClients();
      return records
        .filter((record) => !record.archived)
        .map((record) => ({
          id: record.id,
          label: record.nickname,
        }));
    },

    async loadReceipts() {
      return unsupported();
    },

    async createReceipt() {
      return unsupported();
    },

    async uploadFile() {
      return unsupported();
    },

    async deleteReceipt() {
      return unsupported();
    },
  };
}
