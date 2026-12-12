// Operations of one stage: scheduled cleanup, alarms, budget (DEPLOY-01).
// The cleanup runs once a day from EventBridge Scheduler. There is no polling
// and no keep-alive call. Every job is idempotent, so a retry is safe.
import type { StagePolicy } from './stages';
import type { StageApi } from './api';

export const CLEANUP_SCHEDULE = 'cron(30 2 * * ? *)';
export const CLEANUP_RETRY_ATTEMPTS = 1;

export function createOperations(policy: StagePolicy, api: StageApi): void {
  void api;
  if (policy.monthlyBudgetUsd <= 0) {
    throw new Error('Every cloud stage needs a budget');
  }
  // D2: aws.budgets.Budget (80 % actual, 100 % forecast), CloudWatch alarms
  // for 5xx, throttles and errors, aws.scheduler.Schedule for the cleanup.
  throw new Error('The operations module is implemented in D2');
}
