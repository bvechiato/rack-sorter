import { defineConfig, devices } from '@playwright/test';

/**
 * Playwright E2E (issue #78, Flavor A: mocked app API).
 *
 * Step 2: serve a production build on a fixed local address with no backend.
 * - NOT `npm run dev`: that runs `npm run generate-types`, which needs a live
 *   server on :8000 to fetch `/openapi.json`. Build first, then serve.
 * - Build uses the committed `src/types/api.d.ts`; `vite build` needs no server.
 * - Same origin as the app (`API_HOST = window.location.origin`), so the app's
 *   own HTTP calls can be intercepted per test. Nothing external is required.
 * - Every test gets a fresh browser context + clean storage (Playwright default).
 */
const PORT = 4173;
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: './test/e2e',
  outputDir: './test-results',

  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  reporter: process.env.RS_EMIT_UI_FLOWS
    ? [[process.env.CI ? 'github' : 'list'], ['./test/e2e/uiFlowReporter.ts']]
    : (process.env.CI ? 'github' : 'list'),

  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],

  use: {
    baseURL: BASE_URL,
    // Fresh browser state per test; no shared storage. (No backend session.)
    storageState: undefined,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },

  webServer: {
    command: `npm run build && npm run preview -- --port ${PORT} --strictPort`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
