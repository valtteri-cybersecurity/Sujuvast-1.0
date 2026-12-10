/**
 * A client as the client views show it. The fields follow the backend ClientResponse schema;
 * archived and serviceIds have no backend counterpart yet and come from the preview data only.
 */
export interface ClientRecord {
  id: number;
  firstName: string;
  lastName: string;
  phone: string | null;
  email: string | null;
  /** The address is kept for a later route calculation. No map service is used. */
  streetAddress: string | null;
  postalCode: string | null;
  city: string | null;
  /** An archived client is kept but not offered for new visits. */
  archived: boolean;
  /** The linked services in the order they are listed; the first active one is the default. */
  serviceIds: number[];
}

/** The fields of the client form as typed. */
export interface ClientDraft {
  firstName: string;
  lastName: string;
  phone: string;
  email: string;
  streetAddress: string;
  postalCode: string;
  city: string;
  serviceIds: number[];
}

export type ClientField = 'firstName' | 'lastName' | 'phone' | 'email' | 'streetAddress' | 'postalCode' | 'city';

export type ClientErrors = Partial<Record<ClientField, string>>;

/** Matches the backend ClientCreate schema. Extra fields are rejected there. */
export interface ClientCreateRequest {
  first_name: string;
  last_name: string;
  phone: string | null;
  email: string | null;
  street_address: string | null;
  postal_code: string | null;
  city: string | null;
}

/** Matches the backend ClientUpdate schema (PATCH): an explicit null clears a field. */
export type ClientUpdateRequest = Partial<ClientCreateRequest>;
