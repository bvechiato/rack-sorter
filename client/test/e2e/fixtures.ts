import { test as base, expect } from '@playwright/test';
import { installMockAppApi, type MockAppApi } from './mockApi';

/**
 * E2E test fixture (Step 3/4/5). Per test, installs the mocked app API (network boundary
 * only) on a fresh browser context. Real app, store, DOM, events, focus, storage.
 *
 * `mockApi` is an AUTO fixture: installed for every test (Playwright fixtures are lazy),
 * so app HTTP calls are always mocked; inject `mockApi` to read captured requests/override.
 */
export const test = base.extend<{ mockApi: MockAppApi }>({
  mockApi: [
    async ({ page, baseURL }, use) => {
      const api = await installMockAppApi(page, {}, baseURL ?? 'http://127.0.0.1:4173');
      await use(api);
    },
    { auto: true },
  ],
});

export { expect };
