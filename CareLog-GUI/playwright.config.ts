import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    viewport: { width: 1440, height: 1024 },
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4173',
    url: 'http://127.0.0.1:4173/kirjaudu',
    reuseExistingServer: !process.env.CI,
    // The end-to-end tests cover the business client views, which are packaged for 2.0.
    env: { VITE_BUSINESS_PREVIEW: 'true' },
    timeout: 120000,
  },
});
