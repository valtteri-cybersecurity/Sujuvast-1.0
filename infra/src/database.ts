// Database of one stage (DEPLOY-04, AD-03). The service is not approved yet.
// D1 recommendation: Aurora PostgreSQL Serverless v2 (0 ACU minimum) for 1.0,
// Aurora DSQL only after its migration plan. See infra/design/D1-database.md.
// The cluster, its network and parameter group belong to the human-run
// foundation stack; this application stack only receives its identifiers.
import type { StagePolicy } from './stages';

export type DatabaseEngine = 'undecided' | 'aurora-postgresql-serverless-v2' | 'aurora-dsql';

// Changed only by a reviewed commit after the database gate (A + B + D).
export const DATABASE_ENGINE: DatabaseEngine = 'undecided';

export interface StageDatabase {
  readonly engine: DatabaseEngine;
  readonly resourceId: string;
  readonly host: string;
}

export function createDatabase(policy: StagePolicy): StageDatabase {
  if (DATABASE_ENGINE === 'undecided') {
    throw new Error('The database service of ' + policy.name + ' is not approved yet');
  }
  throw new Error('The database module is implemented in D2');
}
