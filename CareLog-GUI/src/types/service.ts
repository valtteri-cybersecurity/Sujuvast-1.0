/**
 * A service as the service views show it. The fields follow the backend ServiceResponse schema;
 * archived has no backend counterpart yet and comes from the preview data only.
 */
export interface ServiceRecord {
  id: number;
  name: string;
  description: string | null;
  /** Decimal string such as 32.00, or null when the service has no hourly price. */
  defaultHourlyRate: string | null;
  /** An archived service is kept but not offered for new visits. */
  archived: boolean;
  /** Usual length in minutes. Only the preview data has it; the views do not edit it. */
  defaultDurationMinutes?: number;
}

/** The fields of the service form as typed. */
export interface ServiceDraft {
  name: string;
  description: string;
  hourlyRate: string;
}

export type ServiceField = 'name' | 'description' | 'hourlyRate';

export type ServiceErrors = Partial<Record<ServiceField, string>>;

/** Matches the backend ServiceCreate schema. Extra fields are rejected there. */
export interface ServiceCreateRequest {
  name: string;
  description: string | null;
  default_hourly_rate: string | null;
}

/** Matches the backend ServiceUpdate schema (PATCH): an explicit null clears a field. */
export type ServiceUpdateRequest = Partial<ServiceCreateRequest>;
