// Synthetic nicknames of the development preview. No real person is named.
import type { AliasClientGateway } from '../features/clients/alias/aliasClientGateway';
import type { AliasClientRecord } from '../types/aliasClient';

const records: AliasClientRecord[] = [
  { id: 1, nickname: 'Pikku Pihlaja', archived: false },
  { id: 2, nickname: 'Torstain asiakas', archived: false },
  { id: 3, nickname: 'Mansikka', archived: false },
];
let nextId = records.length;

export const previewAliasClientGateway: AliasClientGateway = {
  isPreview: true,

  async loadClients() {
    const clients: AliasClientRecord[] = [];
    for (const record of records) {
      clients.push({ ...record });
    }
    return clients;
  },

  async createClient(nickname: string) {
    nextId += 1;
    records.push({ id: nextId, nickname, archived: false });
    return { id: nextId };
  },

  async updateClient(clientId: number, nickname: string) {
    for (const record of records) {
      if (record.id === clientId) {
        record.nickname = nickname;
        return;
      }
    }
    throw new Error('Asiakasta ei löytynyt.');
  },
};
