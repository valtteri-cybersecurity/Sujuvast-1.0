import type { RouteGateway } from '../features/routes/routeGateway';
import { VisitGatewayError } from '../features/visits/visitGateway';
import { createOrganizationRequests } from './organizationRequests';

function unsupported(): never {
  throw new VisitGatewayError('forbidden');
}

/** No Business trip endpoints may be used by the Alias route profile. */
export function createHttpAliasRouteGateway(organizationId: number): RouteGateway {
  createOrganizationRequests(organizationId);

  return {
    isPreview: false,
    errandSearch: null,

    async load() {
      return unsupported();
    },

    async createRoute() {
      return unsupported();
    },

    async updateRoute() {
      return unsupported();
    },

    async deleteRoute() {
      return unsupported();
    },

    async createPlace() {
      return unsupported();
    },

    async updatePlace() {
      return unsupported();
    },

    async deletePlace() {
      return unsupported();
    },

    distanceKm() {
      return null;
    },
  };
}
