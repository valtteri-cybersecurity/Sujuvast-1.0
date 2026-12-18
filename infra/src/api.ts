// API workloads of one stage (DEPLOY-01, DEPLOY-03).
// Three API functions share the code but not the identity (infra/design/architecture.md
// section 5): api-identity (authentication, MFA, email; seed key),
// api-activation (A's "activation" capability; no key) and api-business
// (every other route; business field key). The ASGI handler module is a
// change request to agents A and B and does not exist yet.
import environments from '../config/environments.json';
import type { StagePolicy } from './stages';
import type { StageKeys } from './keys';
import type { StageDatabase } from './database';

export interface StageApi {
  readonly url: string;
}

// The HTTP API integration ends at 30 seconds; an Aurora resume from 0 ACU
// can take up to 15 seconds.
export const API_TIMEOUT_SECONDS = 29;
export const API_MEMORY_MB = 1024;

// Throttling and reserved concurrency come only from the stage configuration
// (config/environments.json). They bound the cost and the database load.
export function apiLimits(policy: StagePolicy): { rateLimit: number; burstLimit: number } {
  const throttle = environments.environments[policy.name].apiThrottle;
  if (throttle === null) {
    throw new Error('The stage has no API limits');
  }
  return throttle;
}

export function createApi(policy: StagePolicy, keys: StageKeys, database: StageDatabase): StageApi {
  if (policy.apiDomain === null || policy.runtimeMode === null) {
    throw new Error('The stage has no API');
  }
  void keys;
  void database;
  void apiLimits(policy);
  // D2: aws.lambda.Function for the application functions (python3.12,
  // arm64, prebuilt zip from CI) with the pre-created roles of the
  // foundation stack, sst.aws.ApiGatewayV2 with route throttling, the custom
  // domain and the default execute-api endpoint disabled.
  throw new Error('The API module is implemented in D2');
}
