/// <reference path="./.sst/platform/config.d.ts" />
// Sujuvast 1.0 application infrastructure (SST v4). D1: planning only.
// app() and run() refuse every stage that src/stages.ts has not opened, and
// app() also refuses placeholder account ids. The account guard of the AWS
// provider does not cover the SST bootstrap (state bucket, parameters), so the
// bootstrap is a separate, human-run D2 step. Roles, keys, key policies, VPC,
// database, certificates and DNS belong to the human-run foundation stack,
// never to this CI-deployed application stack (infra/design/architecture.md, ADR-03).
// No command of this file may be run before D2 is approved.

export default $config({
  app(input) {
    // Imports inside app() and run() follow the SST rules for this file.
    const stages = require('./src/stages') as typeof import('./src/stages');
    // D1 gate, first: no command (also remove, refresh, state or secret, which
    // may not run run()) gets past app() for a stage that is not opened.
    stages.assertDeployAllowed(input?.stage ?? '');
    const policy = stages.getStagePolicy(input?.stage ?? '');
    return {
      name: 'sujuvast',
      home: 'aws',
      removal: policy.removal,
      protect: policy.protect,
      providers: {
        aws: {
          region: stages.REGION,
          // The provider refuses every other account, so the credentials of
          // one environment cannot change another one.
          allowedAccountIds: stages.allowedAccountIds(policy),
        },
      },
    };
  },
  async run() {
    const stages = await import('./src/stages');
    stages.assertDeployAllowed($app.stage);
    // The gate above is the second layer and must stay the first statement.

    const policy = stages.getStagePolicy($app.stage);
    const { createKeys } = await import('./src/keys');
    const { createDatabase } = await import('./src/database');
    const { createApi } = await import('./src/api');
    const { createWeb } = await import('./src/web');
    const { createOperations } = await import('./src/operations');

    if (!policy.api) {
      // The demo stage is a static site only: no API, database or keys.
      const web = createWeb(policy, null);
      return { web: web.url };
    }

    const keys = createKeys(policy);
    const database = createDatabase(policy);
    const api = createApi(policy, keys, database);
    const web = createWeb(policy, api.url);
    createOperations(policy, api);
    return { web: web.url, api: api.url };
  },
});
