// Rules of the service views. The limits are those of the backend service layer.
import type { ServiceCreateRequest, ServiceDraft, ServiceErrors, ServiceRecord } from '../../types/service';
import type { DirectoryFilter } from '../directory/directoryRules';
import {
  characterCount,
  compareNames,
  hasNullCharacter,
  matchesFilter,
  matchesSearch,
  optionalText,
} from '../directory/directoryRules';
import { centsToDecimal, decimalInCents, formatPriceInput } from '../visits/visitRules';

const MAXIMUM_NAME_LENGTH = 150;
const MAXIMUM_DESCRIPTION_BYTES = 65535;

/** The form fields in the order they are shown, for moving focus to the first error. */
export const serviceFieldOrder = ['name', 'description', 'hourlyRate'];

/** For example 32,00 €/h, or an empty text when the service has no hourly price. */
export function formatHourlyRate(rate: string | null): string {
  if (rate === null) {
    return '';
  }
  return `${formatPriceInput(rate)} €/h`;
}

export function createServiceDraft(service: ServiceRecord | null): ServiceDraft {
  if (!service) {
    return { name: '', description: '', hourlyRate: '' };
  }
  return {
    name: service.name,
    description: service.description ?? '',
    hourlyRate: formatPriceInput(service.defaultHourlyRate),
  };
}

export interface ServiceBuildResult {
  errors: ServiceErrors;
  request: ServiceCreateRequest | null;
}

/** Checks the form and builds the request. An empty price means that the service has none. */
export function buildServiceRequest(draft: ServiceDraft): ServiceBuildResult {
  const errors: ServiceErrors = {};

  const name = draft.name.trim();
  if (!name) {
    errors.name = 'Anna palvelun nimi.';
  } else if (hasNullCharacter(name)) {
    errors.name = 'Nimessä on merkki, jota ei voi tallentaa.';
  } else if (characterCount(name) > MAXIMUM_NAME_LENGTH) {
    errors.name = `Nimi voi olla enintään ${MAXIMUM_NAME_LENGTH} merkkiä.`;
  }

  const description = draft.description.trim();
  if (hasNullCharacter(description)) {
    errors.description = 'Kuvauksessa on merkki, jota ei voi tallentaa.';
  } else if (new TextEncoder().encode(description).length > MAXIMUM_DESCRIPTION_BYTES) {
    errors.description = 'Kuvaus on liian pitkä.';
  }

  let rate: string | null = null;
  if (draft.hourlyRate.trim()) {
    const cents = decimalInCents(draft.hourlyRate);
    if (cents === null) {
      errors.hourlyRate = 'Anna hinta euroina, esimerkiksi 32,50.';
    } else {
      rate = centsToDecimal(cents);
    }
  }

  if (Object.keys(errors).length > 0) {
    return { errors, request: null };
  }
  return {
    errors,
    request: { name, description: optionalText(description), default_hourly_rate: rate },
  };
}

function compareServices(first: ServiceRecord, second: ServiceRecord): number {
  return compareNames(first.name, second.name);
}

/** The services of the chosen list that match the search, by name. */
export function filterServices(services: ServiceRecord[], query: string, filter: DirectoryFilter): ServiceRecord[] {
  const found: ServiceRecord[] = [];
  for (const service of services) {
    if (matchesFilter(service.archived, filter) && matchesSearch([service.name, service.description], query)) {
      found.push(service);
    }
  }
  found.sort(compareServices);
  return found;
}

export function findService(services: ServiceRecord[], serviceId: number | null): ServiceRecord | null {
  for (const service of services) {
    if (service.id === serviceId) {
      return service;
    }
  }
  return null;
}
