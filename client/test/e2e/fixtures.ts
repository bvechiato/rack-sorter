import { test as base, expect } from '@playwright/test';
import { installMockAppApi, type MockAppApi } from './mockApi';
import { attachUiFlowRecorder } from './uiFlowRecorder';

/**
 * E2E test fixture (Step 3/4/5). Per test, installs the mocked app API (network boundary
 * only) on a fresh browser context. Real app, store, DOM, events, focus, storage.
 *
 * `mockApi` is an AUTO fixture: installed for every test (Playwright fixtures are lazy),
 * so app HTTP calls are always mocked; inject `mockApi` to read captured requests/override.
 * When `RS_EMIT_UI_FLOWS` is set, also records key screenshots + API calls for storyboards.
 */
export const test = base.extend<{ mockApi: MockAppApi }>({
  mockApi: [
    async ({ page, baseURL }, use, testInfo) => {
      const api = await installMockAppApi(page, {}, baseURL ?? 'http://127.0.0.1:4173');
      const emitDir = process.env.RS_EMIT_UI_FLOWS;
      const recorder = emitDir ? attachUiFlowRecorder(page, api, testInfo, emitDir) : null;
      await use(api);
      if (recorder) {
        await recorder.finish();
      }
    },
    { auto: true },
  ],
});

export { expect };
