// Rules of the client views. The limits are those of the backend client service.
import type { ClientCreateRequest, ClientDraft, ClientErrors, ClientRecord } from '../../types/client';
import type { ServiceRecord } from '../../types/service';
import type { DirectoryFilter } from '../directory/directoryRules';
import {
  characterCount,
  compareNames,
  hasNullCharacter,
  matchesFilter,
  matchesSearch,
  optionalText,
} from '../directory/directoryRules';

const MAXIMUM_NAME_LENGTH = 100;
const MAXIMUM_PHONE_LENGTH = 50;
const MAXIMUM_EMAIL_LENGTH = 255;
const MAXIMUM_STREET_LENGTH = 255;
const MAXIMUM_POSTAL_CODE_LENGTH = 20;
const MAXIMUM_CITY_LENGTH = 100;

const PHONE_CHARACTERS = '0123456789 +-()';

/** The form fields in the order they are shown, for moving focus to the first error. */
export const clientFieldOrder = ['firstName', 'lastName', 'phone', 'streetAddress', 'postalCode', 'city', 'email'];

export function clientName(client: ClientRecord): string {
  return `${client.firstName} ${client.lastName}`.trim();
}

/** For example Esimerkkikatu 1, 00100 Esimerkkilä; empty when no address is given. */
export function clientAddress(client: ClientRecord): string {
  const parts: string[] = [];
  if (client.streetAddress) {
    parts.push(client.streetAddress);
  }
  let place = '';
  if (client.postalCode) {
    place = client.postalCode;
  }
  if (client.city) {
    place = `${place} ${client.city}`.trim();
  }
  if (place) {
    parts.push(place);
  }
  return parts.join(', ');
}

export function createClientDraft(client: ClientRecord | null): ClientDraft {
  if (!client) {
    return {
      firstName: '',
      lastName: '',
      phone: '',
      email: '',
      streetAddress: '',
      postalCode: '',
      city: '',
      serviceIds: [],
    };
  }
  return {
    firstName: client.firstName,
    lastName: client.lastName,
    phone: client.phone ?? '',
    email: client.email ?? '',
    streetAddress: client.streetAddress ?? '',
    postalCode: client.postalCode ?? '',
    city: client.city ?? '',
    serviceIds: [...client.serviceIds],
  };
}

function nameError(value: string, missingMessage: string): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) {
    return missingMessage;
  }
  if (hasNullCharacter(trimmed)) {
    return 'Nimessä on merkki, jota ei voi tallentaa.';
  }
  if (characterCount(trimmed) > MAXIMUM_NAME_LENGTH) {
    return `Nimi voi olla enintään ${MAXIMUM_NAME_LENGTH} merkkiä.`;
  }
  return undefined;
}

function phoneError(value: string): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) {
    return undefined;
  }
  if (characterCount(trimmed) > MAXIMUM_PHONE_LENGTH) {
    return `Puhelinnumero voi olla enintään ${MAXIMUM_PHONE_LENGTH} merkkiä.`;
  }
  let hasDigit = false;
  for (const character of trimmed) {
    if (!PHONE_CHARACTERS.includes(character)) {
      return 'Anna puhelinnumero numeroina, esimerkiksi 040 123 4567.';
    }
    if (character >= '0' && character <= '9') {
      hasDigit = true;
    }
  }
  if (!hasDigit) {
    return 'Anna puhelinnumero numeroina, esimerkiksi 040 123 4567.';
  }
  return undefined;
}

/** The same checks as the backend: one @, a local part and a domain, no spaces. */
function emailError(value: string): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) {
    return undefined;
  }
  if (characterCount(trimmed) > MAXIMUM_EMAIL_LENGTH) {
    return `Sähköposti voi olla enintään ${MAXIMUM_EMAIL_LENGTH} merkkiä.`;
  }
  const parts = trimmed.split('@');
  let isValid = parts.length === 2 && parts[0] !== '' && parts[1] !== '';
  for (const character of trimmed) {
    if (character.trim() === '' || character === '\u0000') {
      isValid = false;
    }
  }
  if (!isValid) {
    return 'Anna sähköposti muodossa nimi@esimerkki.fi.';
  }
  return undefined;
}

function textError(value: string, maximum: number, label: string): string | undefined {
  const trimmed = value.trim();
  if (hasNullCharacter(trimmed)) {
    return `${label} sisältää merkin, jota ei voi tallentaa.`;
  }
  if (characterCount(trimmed) > maximum) {
    return `${label} voi olla enintään ${maximum} merkkiä.`;
  }
  return undefined;
}

function postalCodeError(value: string): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) {
    return undefined;
  }
  if (characterCount(trimmed) > MAXIMUM_POSTAL_CODE_LENGTH) {
    return `Postinumero voi olla enintään ${MAXIMUM_POSTAL_CODE_LENGTH} numeroa.`;
  }
  for (const character of trimmed) {
    if (character < '0' || character > '9') {
      return 'Anna postinumero numeroina, esimerkiksi 00100.';
    }
  }
  return undefined;
}

export interface ClientBuildResult {
  errors: ClientErrors;
  request: ClientCreateRequest | null;
}

/** Checks the form and builds the request. Empty optional fields are sent as null. */
export function buildClientRequest(draft: ClientDraft): ClientBuildResult {
  const errors: ClientErrors = {};
  const checks: [keyof ClientErrors, string | undefined][] = [
    ['firstName', nameError(draft.firstName, 'Anna etunimi.')],
    ['lastName', nameError(draft.lastName, 'Anna sukunimi.')],
    ['phone', phoneError(draft.phone)],
    ['email', emailError(draft.email)],
    ['streetAddress', textError(draft.streetAddress, MAXIMUM_STREET_LENGTH, 'Katuosoite')],
    ['postalCode', postalCodeError(draft.postalCode)],
    ['city', textError(draft.city, MAXIMUM_CITY_LENGTH, 'Postitoimipaikka')],
  ];
  for (const [field, message] of checks) {
    if (message) {
      errors[field] = message;
    }
  }
  if (Object.keys(errors).length > 0) {
    return { errors, request: null };
  }
  return {
    errors,
    request: {
      first_name: draft.firstName.trim(),
      last_name: draft.lastName.trim(),
      phone: optionalText(draft.phone),
      email: optionalText(draft.email),
      street_address: optionalText(draft.streetAddress),
      postal_code: optionalText(draft.postalCode),
      city: optionalText(draft.city),
    },
  };
}

function compareClients(first: ClientRecord, second: ClientRecord): number {
  return compareNames(clientName(first), clientName(second));
}

/** A phone number or search text without its spaces and hyphens. */
function withoutPhoneSeparators(value: string): string {
  let compact = '';
  for (const character of value) {
    if (character !== ' ' && character !== '-') {
      compact += character;
    }
  }
  return compact;
}

/** True when the search looks like a phone number that the client's number contains, separators ignored. */
export function matchesPhone(phone: string | null, query: string): boolean {
  if (!phone) {
    return false;
  }
  const wanted = withoutPhoneSeparators(query.trim());
  let hasDigit = false;
  for (const character of wanted) {
    if (character >= '0' && character <= '9') {
      hasDigit = true;
    } else if (character !== '+') {
      return false;
    }
  }
  if (!hasDigit) {
    return false;
  }
  return withoutPhoneSeparators(phone).includes(wanted);
}

/** The clients of the chosen list that match the search, by name. */
export function filterClients(clients: ClientRecord[], query: string, filter: DirectoryFilter): ClientRecord[] {
  const found: ClientRecord[] = [];
  for (const client of clients) {
    const texts = [clientName(client), client.phone, client.email, clientAddress(client)];
    const matches = matchesSearch(texts, query) || matchesPhone(client.phone, query);
    if (matchesFilter(client.archived, filter) && matches) {
      found.push(client);
    }
  }
  found.sort(compareClients);
  return found;
}

/** The linked services of a client in their order. A service that no longer exists is skipped. */
export function linkedServices(client: ClientRecord, services: ServiceRecord[]): ServiceRecord[] {
  const linked: ServiceRecord[] = [];
  for (const serviceId of client.serviceIds) {
    for (const service of services) {
      if (service.id === serviceId) {
        linked.push(service);
      }
    }
  }
  return linked;
}

/** The first linked service that is not archived: the visit views fill it in for the client. */
export function defaultServiceId(client: ClientRecord, services: ServiceRecord[]): number | undefined {
  for (const service of linkedServices(client, services)) {
    if (!service.archived) {
      return service.id;
    }
  }
  return undefined;
}

export function findClient(clients: ClientRecord[], clientId: number | null): ClientRecord | null {
  for (const client of clients) {
    if (client.id === clientId) {
      return client;
    }
  }
  return null;
}
