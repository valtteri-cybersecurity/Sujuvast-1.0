import type { ServiceCreateRequest, ServiceRecord, ServiceUpdateRequest } from '../../types/service';

/**
 * The only way the service views reach data. Organization scope is fixed by the implementation.
 * Backend counterparts: GET /v1/services, POST /v1/services and PATCH /v1/services/{id}.
 * Archiving and restoring a service have no backend endpoint yet, so only the preview
 * implements them.
 */
export interface ServiceGateway {
  /** True when nothing is sent to a server. The views say so after a save. */
  readonly isPreview: boolean;
  /** Every service, the archived ones included. */
  loadServices(): Promise<ServiceRecord[]>;
  createService(request: ServiceCreateRequest): Promise<{ id: number }>;
  updateService(serviceId: number, changes: ServiceUpdateRequest): Promise<void>;
  /** Null while services cannot be archived; the views then offer no archive actions. */
  readonly archiveService: ((serviceId: number) => Promise<void>) | null;
  readonly restoreService: ((serviceId: number) => Promise<void>) | null;
}
