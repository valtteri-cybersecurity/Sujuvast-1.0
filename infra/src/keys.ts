// KMS keys of one stage (DEPLOY-01, DEPLOY-03, AD-03).
// The keys and their key policies (infra/iam/keypolicy-*.json) are created in
// the human-run foundation stack, with resource-level protect and
// retainOnDelete in production. This CI-deployed application stack only
// receives their ARNs. It never creates, changes or deletes a key, so the CI
// role needs no KMS permission at all.
import type { StagePolicy } from './stages';

export interface StageKeys {
  readonly businessFieldArn: string;
  readonly authenticatorSeedArn: string;
}

export const KEY_PURPOSES: readonly string[] = ['business-field', 'authenticator-seed'];

export function createKeys(policy: StagePolicy): StageKeys {
  for (const purpose of KEY_PURPOSES) {
    if (!policy.kmsKeys.includes(purpose)) {
      throw new Error('The stage configuration is missing a key purpose');
    }
  }
  // D2: read the ARNs from the outputs of the foundation stack.
  throw new Error('The key ARNs of the foundation stack are wired in D2');
}
