// Static React frontend of one stage (DEPLOY-01, DEPLOY-02).
// production, development and test are built with "vite build" (no mocks).
// Only the demo stage gets the demo build; see D1-architecture.md.
import type { StagePolicy } from './stages';

export interface StageWeb {
  readonly url: $util.Output<string>;
}

export function createWeb(policy: StagePolicy, apiUrl: string | null): StageWeb {
  if (policy.demoContent && apiUrl !== null) {
    throw new Error('A demo build must never be connected to an API');
  }
  if (!policy.demoContent && policy.api && apiUrl === null) {
    throw new Error('The application build needs its API');
  }
  // D2: sst.aws.StaticSite with path ../CareLog-GUI, the stage domain and
  // security headers. The certificate is issued in us-east-1 for CloudFront.
  throw new Error('The web module is implemented in D2');
}
