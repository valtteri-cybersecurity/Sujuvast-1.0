import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// Newer Node.js versions define their own Web Storage globals, which hide the jsdom ones.
// Older versions have no such global and may reject the flag, so add it only when needed.
const testWorkerArgs: string[] = [];
if (Object.getOwnPropertyDescriptor(globalThis, 'localStorage')) {
  testWorkerArgs.push('--no-experimental-webstorage');
}

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./tests/unit/setup.ts'],
    include: ['tests/unit/**/*.test.ts', 'tests/unit/**/*.test.tsx'],
    restoreMocks: true,
    // The tests of the business client views, which are packaged for 2.0. The tests of the
    // alias views turn this off.
    env: { VITE_BUSINESS_PREVIEW: 'true' },
    unstubEnvs: true,
    pool: 'forks',
    execArgv: testWorkerArgs,
  },
});
