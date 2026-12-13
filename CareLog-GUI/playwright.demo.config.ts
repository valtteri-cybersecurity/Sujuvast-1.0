import { defineConfig } from '@playwright/test';

// Serves the static demo build (npm run build:demo) the way a static host would.
export default defineConfig({
  testDir: './tests/e2e-demo',
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:4174',
    viewport: { width: 1440, height: 1024 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: 'node node_modules/vite/bin/vite.js preview --outDir dist-demo --host 127.0.0.1 --port 4174 --strictPort',
    url: 'http://127.0.0.1:4174/kirjaudu',
    reuseExistingServer: false,
    timeout: 120000,
  },
});
