// Stage policy of the Sujuvast infrastructure (DEPLOY-02).
// This module has no SST globals, so its rules can be read and checked alone.
import environments from '../config/environments.json';

// D1 is a planning phase. Every SST command for every stage is refused here,
// in app() and in run(). Only a reviewed commit that adds one stage to this
// list can open it, and D2 still needs the account ids and the approval gates
// of all four agents. development is opened first, production last.
export const DEPLOY_PHASE: string = 'D1-plan-only';
const DEPLOY_ALLOWED_STAGES: readonly string[] = [];

export type StageName = 'development' | 'test' | 'demo' | 'production';

export interface StagePolicy {
  readonly name: StageName;
  readonly account: string;
  readonly runtimeMode: string | null;
  readonly webDomain: string;
  readonly apiDomain: string | null;
  readonly api: boolean;
  readonly kmsKeys: readonly string[];
  readonly demoContent: boolean;
  readonly logRetentionDays: number;
  readonly removal: 'remove' | 'retain';
  readonly protect: boolean;
  readonly monthlyBudgetUsd: number;
}

const STAGE_NAMES: readonly StageName[] = ['development', 'test', 'demo', 'production'];

export const REGION: string = environments.region;
export const CERTIFICATE_REGION: string = environments.certificateRegion;

// Returns the policy of a stage, or throws for any other stage name. Personal
// stages are not allowed, so a mistyped stage cannot create a new environment.
export function getStagePolicy(stage: string): StagePolicy {
  let name: StageName | null = null;
  for (const candidate of STAGE_NAMES) {
    if (candidate === stage) {
      name = candidate;
    }
  }
  if (name === null) {
    throw new Error('Unknown stage. Allowed stages: ' + STAGE_NAMES.join(', '));
  }

  const entry = environments.environments[name];
  if (entry.account === null || entry.webDomain === null) {
    throw new Error('The stage has no cloud configuration');
  }
  if (entry.removal !== 'remove' && entry.removal !== 'retain') {
    throw new Error('The stage has an invalid removal policy');
  }

  return {
    name,
    account: entry.account,
    runtimeMode: entry.runtimeMode,
    webDomain: entry.webDomain,
    apiDomain: entry.apiDomain,
    api: entry.api,
    kmsKeys: entry.kmsKeys,
    demoContent: entry.demoContent,
    logRetentionDays: entry.logRetentionDays,
    removal: entry.removal,
    protect: entry.protect,
    monthlyBudgetUsd: entry.monthlyBudgetUsd,
  };
}

// The AWS provider refuses to act in any account except the one of the stage.
// Placeholder ids are refused, so nothing runs before the real ids are set.
export function allowedAccountIds(policy: StagePolicy): string[] {
  const account = policy.account;
  if (account.startsWith(environments.accountPlaceholderPrefix)) {
    throw new Error('The AWS account id of the stage is not configured');
  }
  if (account.length !== 12) {
    throw new Error('The AWS account id of the stage is invalid');
  }
  for (const character of account) {
    if (character < '0' || character > '9') {
      throw new Error('The AWS account id of the stage is invalid');
    }
  }
  return [account];
}

// Throws unless the stage has been opened by a reviewed commit.
export function assertDeployAllowed(stage: string): void {
  if (!DEPLOY_ALLOWED_STAGES.includes(stage)) {
    throw new Error('SST commands are disabled in phase ' + DEPLOY_PHASE + ' for this stage.');
  }
}

// Resource names: sujuvast-<stage>-<component>.
export function resourceName(policy: StagePolicy, component: string): string {
  return 'sujuvast-' + policy.name + '-' + component;
}
