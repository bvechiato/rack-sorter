import { test, expect } from './fixtures';
import { keywordSearch } from './flow';
import { pickAnchorImage } from './upload';
import { SESSION_TOKEN, UPLOAD_TOKEN } from './canned';

test.describe('Session tokens', () => {
  test('Reuse photo analysis session token for image search without numeric IDs', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();

    const analyze = mockApi.requestsTo('analyze')[0];
    expect(analyze.headers['x-session-token']).toBeUndefined(); // /analyze is unauthenticated

    const fi = mockApi.requestsTo('fetchInitial')[0];
    expect(fi.headers['x-session-token']).toBeDefined();
    const body = fi.body as Record<string, unknown>;
    expect(body.uploadId).toBeUndefined();
    expect(body.query_id).toBeUndefined();
    expect(mockApi.requestsTo('searchKeyword').length).toBe(0);
  });

  test('Mint fresh session token for keyword search with no upload ID', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const kw = mockApi.requestsTo('searchKeyword')[0];
    // keyword-only search mints a fresh session, so it sends no existing token header
    expect(kw.headers['x-session-token']).toBeUndefined();
    const body = kw.body as Record<string, unknown>;
    expect(body.uploadId).toBeUndefined();
    expect(body.query_id).toBeUndefined();
    expect(mockApi.requestsTo('fetchInitial').length).toBe(0);
    // the returned token is reused by the next session-scoped request
    await page.locator('.product-card').first().click();
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    expect(mockApi.requestsTo('rerankBatch')[0].headers['x-session-token']).toBeDefined();
  });

  test('Send session token header on every search, rating, and undo request', async ({ page, mockApi }) => {
    // image mode: /fetch_initial carries the header
    await page.goto('/');
    await pickAnchorImage(page);
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    expect(mockApi.requestsTo('fetchInitial')[0].headers['x-session-token']).toBeDefined();

    // keyword mode: GET /trait-profile and POST /rerank_batch carry the (minted) token
    await page.goto('/');
    await keywordSearch(page, 'striped');
    await page.locator('.product-card').first().click();
    await page.getByRole('button', { name: /Trait axes/ }).click();
    await expect(page.locator('.trait-radar svg[role="img"]')).toBeVisible();
    expect(mockApi.requestsTo('traitProfile')[0].headers['x-session-token']).toBeDefined();

    await page.getByRole('button', { name: 'More like this' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    expect(mockApi.requestsTo('rerankBatch')[0].headers['x-session-token']).toBeDefined();
  });

  test('Show session expired message on 401 unauthorized response', async ({ page, mockApi }) => {
    await mockApi.fail('fetchInitial', 401, { detail: 'invalid or revoked session token' });
    await page.goto('/');
    await pickAnchorImage(page);
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.toast-error')).toContainText('Session expired. Start a new search.');
    await expect(page.locator('.setup-screen')).toBeVisible();
  });

  test('Keep session token out of browser URLs and query parameters', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    for (const req of mockApi.requests) {
      expect(req.url).not.toContain(SESSION_TOKEN);
      expect(req.url).not.toContain(UPLOAD_TOKEN);
      expect(req.query).not.toHaveProperty('uploadId');
      expect(req.query).not.toHaveProperty('query_id');
      expect(req.query).not.toHaveProperty('token');
    }
  });
});
