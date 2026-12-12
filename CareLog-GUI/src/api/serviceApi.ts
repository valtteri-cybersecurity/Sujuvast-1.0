// HTTP implementation of the service gateway. It is connected once authentication
// provides a session and the selected organization.
import type { ServiceGateway } from '../features/services/serviceGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import type { ServiceCreateRequest, ServiceRecord, ServiceUpdateRequest } from '../types/service';
import { asRows, createOrganizationRequests, isValidId } from './organizationRequests';

function optionalText(value: unknown): string | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  return value;
}

/** The backend has no archived services, so every service loaded here is active. */
function toServiceRecord(row: Record<string, unknown>): ServiceRecord {
  if (!isValidId(row.id) || typeof row.name !== 'string') {
    throw new VisitGatewayError('unavailable');
  }
  return {
    id: row.id,
    name: row.name,
    description: optionalText(row.description),
    defaultHourlyRate: optionalText(row.default_hourly_rate),
    archived: false,
  };
}

/**
 * organizationId only selects the organization. It must come from the signed-in
 * session context, never from user input; the backend checks the membership.
 */
export function createHttpServiceGateway(organizationId: number): ServiceGateway {
  const requests = createOrganizationRequests(organizationId);

  return {
    isPreview: false,

    async loadServices() {
      const rows = asRows(await requests.read<unknown>('/v1/services'));
      const services: ServiceRecord[] = [];
      for (const row of rows) {
        services.push(toServiceRecord(row));
      }
      return services;
    },

    async createService(request: ServiceCreateRequest) {
      const created = await requests.write<unknown>('/v1/services', 'POST', request);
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

    async updateService(serviceId: number, changes: ServiceUpdateRequest) {
      // The id is checked before it becomes part of an address.
      if (!isValidId(serviceId)) {
        throw new VisitGatewayError('invalid');
      }
      await requests.write<void>(`/v1/services/${serviceId}`, 'PATCH', changes);
    },

    // The backend cannot archive or restore a service yet. Nothing is sent.
    async archiveService() {
      throw new VisitGatewayError('unavailable');
    },

    async restoreService() {
      throw new VisitGatewayError('unavailable');
    },
  };
}
