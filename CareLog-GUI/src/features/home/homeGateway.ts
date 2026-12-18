import type { HomeData } from '../../types/home';

/**
 * The only way the home page reaches data. Organization scope is fixed by the implementation.
 * Backend counterparts: GET /v1/reports/summary for today and this week, GET /v1/visits for the
 * next planned visits and GET /v1/clients and /v1/services for their names.
 */
export interface HomeGateway {
  /** True when nothing comes from a server and the figures are synthetic examples. */
  readonly isPreview: boolean;
  load(): Promise<HomeData>;
}
