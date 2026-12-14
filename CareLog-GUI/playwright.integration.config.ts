import { defineConfig } from '@playwright/test';

// APP-INT-01B: the real frontend against the real backend. Runs on the owner's host only. The
// backend (uvicorn --factory devtools.local_app:create_app, CARELOG_LOCAL_RUNTIME=enabled,
// CARELOG_ALLOWED_ORIGINS=http://127.0.0.1:4174) must already listen on CARELOG_API_TARGET
// (default http://127.0.0.1:8000) with the app-int test database (port 5439). The production
// build is served by vite preview, which forwards /api to the backend.
export default defineConfig({
  testDir: './tests/integration',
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
    command: 'npm run build && npx vite preview --host 127.0.0.1 --port 4174 --strictPort',
    url: 'http://127.0.0.1:4174/kirjaudu',
    reuseExistingServer: false,
    timeout: 180000,
  },
});
