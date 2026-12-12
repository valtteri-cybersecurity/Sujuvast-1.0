import { describe, expect, it } from 'vitest';
import {
  buildClientRequest,
  clientAddress,
  createClientDraft,
  defaultServiceId,
  filterClients,
  matchesPhone,
} from '../../src/features/clients/clientRules';
import { matchesSearch, parseDirectoryPath, parseRecordId } from '../../src/features/directory/directoryRules';
import {
  buildServiceRequest,
  createServiceDraft,
  filterServices,
  formatHourlyRate,
} from '../../src/features/services/serviceRules';
import type { ClientRecord } from '../../src/types/client';
import type { ServiceRecord } from '../../src/types/service';

function client(overrides: Partial<ClientRecord>): ClientRecord {
  return {
    id: 1,
    firstName: 'Testi',
    lastName: 'Asiakas',
    phone: null,
    email: null,
    streetAddress: null,
    postalCode: null,
    city: null,
    archived: false,
    serviceIds: [],
    ...overrides,
  };
}

const services: ServiceRecord[] = [
  { id: 1, name: 'Palvelu A', description: 'Ensimmäinen', defaultHourlyRate: '30.00', archived: true },
  { id: 2, name: 'Palvelu B', description: null, defaultHourlyRate: '40.50', archived: false },
];

describe('client rules', () => {
  it('requires the first and last name and sends empty fields as null', () => {
    const empty = buildClientRequest(createClientDraft(null));
    expect(empty.request).toBeNull();
    expect(empty.errors).toEqual({ firstName: 'Anna etunimi.', lastName: 'Anna sukunimi.' });

    const draft = { ...createClientDraft(null), firstName: ' Testi ', lastName: 'Asiakas', city: '  ' };
    expect(buildClientRequest(draft)).toEqual({
      errors: {},
      request: {
        first_name: 'Testi',
        last_name: 'Asiakas',
        phone: null,
        email: null,
        street_address: null,
        postal_code: null,
        city: null,
      },
    });
  });

  it('checks the phone, email, postal code and lengths like the backend', () => {
    const base = { ...createClientDraft(null), firstName: 'A', lastName: 'B' };
    expect(buildClientRequest({ ...base, phone: '040 123 abc' }).errors.phone).toBeTruthy();
    expect(buildClientRequest({ ...base, phone: '+358 (40) 123-4567' }).errors.phone).toBeUndefined();
    expect(buildClientRequest({ ...base, phone: '---' }).errors.phone).toBeTruthy();
    expect(buildClientRequest({ ...base, email: 'nimi@' }).errors.email).toBeTruthy();
    expect(buildClientRequest({ ...base, email: 'a@b@c' }).errors.email).toBeTruthy();
    expect(buildClientRequest({ ...base, email: 'ni mi@example.com' }).errors.email).toBeTruthy();
    expect(buildClientRequest({ ...base, email: 'nimi@example.com' }).errors.email).toBeUndefined();
    expect(buildClientRequest({ ...base, postalCode: '00A00' }).errors.postalCode).toBeTruthy();
    expect(buildClientRequest({ ...base, postalCode: '00100' }).errors.postalCode).toBeUndefined();
    expect(buildClientRequest({ ...base, firstName: 'x'.repeat(101) }).errors.firstName).toBeTruthy();
    expect(buildClientRequest({ ...base, city: 'x'.repeat(101) }).errors.city).toBeTruthy();
    expect(buildClientRequest({ ...base, lastName: 'a\u0000' }).errors.lastName).toBeTruthy();
  });

  it('formats the address and finds the first active linked service', () => {
    expect(clientAddress(client({ streetAddress: 'Katu 1', postalCode: '00100', city: 'Kaupunki' }))).toBe(
      'Katu 1, 00100 Kaupunki',
    );
    expect(clientAddress(client({ city: 'Kaupunki' }))).toBe('Kaupunki');
    expect(clientAddress(client({}))).toBe('');
    expect(defaultServiceId(client({ serviceIds: [1, 2] }), services)).toBe(2);
    expect(defaultServiceId(client({ serviceIds: [1] }), services)).toBeUndefined();
  });

  it('searches by name, phone and address within the active or archived list, by name', () => {
    const clients = [
      client({ id: 1, firstName: 'Örjan', lastName: 'Esim', phone: '040 1' }),
      client({ id: 2, firstName: 'Aino', lastName: 'Esim', city: 'Tampere' }),
      client({ id: 3, firstName: 'Bertta', lastName: 'Esim', archived: true }),
    ];
    const ids = (list: ClientRecord[]) => list.map((item) => item.id);
    expect(ids(filterClients(clients, '', 'active'))).toEqual([2, 1]);
    expect(ids(filterClients(clients, 'tampere', 'active'))).toEqual([2]);
    expect(ids(filterClients(clients, '040', 'active'))).toEqual([1]);
    expect(ids(filterClients(clients, '', 'archived'))).toEqual([3]);
    expect(ids(filterClients(clients, 'aino', 'archived'))).toEqual([]);
  });

  it('finds a phone number whatever spaces and hyphens the number or the search has', () => {
    const clients = [
      client({ id: 1, firstName: 'Aino', lastName: 'Esim', phone: '040 000 0001' }),
      client({ id: 2, firstName: 'Bertta', lastName: 'Esim', phone: '050-123-4567' }),
      client({ id: 3, firstName: 'Cecilia', lastName: 'Esim', phone: '+358 40 765 4321' }),
    ];
    const ids = (list: ClientRecord[]) => list.map((item) => item.id);
    expect(ids(filterClients(clients, '0400000001', 'active'))).toEqual([1]);
    expect(ids(filterClients(clients, '040-000-0001', 'active'))).toEqual([1]);
    expect(ids(filterClients(clients, '050 123 4567', 'active'))).toEqual([2]);
    expect(ids(filterClients(clients, '0501234567', 'active'))).toEqual([2]);
    expect(ids(filterClients(clients, '+35840765', 'active'))).toEqual([3]);
    expect(ids(filterClients(clients, '0000 001', 'active'))).toEqual([1]);
    expect(ids(filterClients(clients, '9999', 'active'))).toEqual([]);
    expect(matchesPhone('040 000 0001', ' - ')).toBe(false);
    expect(matchesPhone(null, '040')).toBe(false);
    expect(matchesPhone('040 000 0001', '040 abc')).toBe(false);
  });
});

describe('service rules', () => {
  it('requires a name and accepts an empty or a decimal hourly price', () => {
    expect(buildServiceRequest(createServiceDraft(null)).errors.name).toBe('Anna palvelun nimi.');
    expect(buildServiceRequest({ name: 'X', description: '', hourlyRate: '12,345' }).errors.hourlyRate).toBeTruthy();
    expect(buildServiceRequest({ name: 'X', description: '', hourlyRate: '-5' }).errors.hourlyRate).toBeTruthy();
    expect(buildServiceRequest({ name: ' X ', description: ' Kuvaus ', hourlyRate: '35,5' })).toEqual({
      errors: {},
      request: { name: 'X', description: 'Kuvaus', default_hourly_rate: '35.50' },
    });
    expect(buildServiceRequest({ name: 'X', description: '', hourlyRate: '' }).request).toEqual({
      name: 'X',
      description: null,
      default_hourly_rate: null,
    });
    expect(buildServiceRequest({ name: 'x'.repeat(151), description: '', hourlyRate: '' }).errors.name).toBeTruthy();
  });

  it('shows prices the Finnish way and filters the lists', () => {
    expect(formatHourlyRate('32.00')).toBe('32,00 €/h');
    expect(formatHourlyRate(null)).toBe('');
    expect(createServiceDraft(services[1]).hourlyRate).toBe('40,50');
    expect(filterServices(services, '', 'active').map((item) => item.id)).toEqual([2]);
    expect(filterServices(services, 'ensimm', 'archived').map((item) => item.id)).toEqual([1]);
  });
});

describe('directory rules', () => {
  it('reads the address of a register view', () => {
    expect(parseDirectoryPath(undefined)).toEqual({ mode: 'browse', id: null });
    expect(parseDirectoryPath('uusi')).toEqual({ mode: 'new', id: null });
    expect(parseDirectoryPath('12')).toEqual({ mode: 'view', id: 12 });
    expect(parseDirectoryPath('12/muokkaa')).toEqual({ mode: 'edit', id: 12 });
    expect(parseDirectoryPath('12/x')).toEqual({ mode: 'missing', id: null });
    expect(parseDirectoryPath('-1')).toEqual({ mode: 'missing', id: null });
    expect(parseRecordId('1e3')).toBeNull();
    expect(parseRecordId('0')).toBeNull();
  });

  it('matches the search ignoring case', () => {
    expect(matchesSearch(['Äiti'], 'äi')).toBe(true);
    expect(matchesSearch([null, 'abc'], 'B')).toBe(true);
    expect(matchesSearch(['abc'], 'x')).toBe(false);
    expect(matchesSearch(['abc'], '  ')).toBe(true);
  });
});
