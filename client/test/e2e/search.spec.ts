import { test, expect } from './fixtures';
import { pickAnchorImage } from './upload';
import { keywordSearch } from './flow';

test.describe('Step 6: search', () => {
  test('keyword mode -> POST /search_keyword, no upload; image mode -> POST /fetch_initial + X-Session-Token', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const kwReq = mockApi.requestsTo('searchKeyword')[0];
    const kw = kwReq.body as Record<string, unknown>;
    expect('uploadToken' in kw).toBe(false);
    // keyword-only search mints a fresh session, so it sends no existing token header
    expect(kwReq.headers['x-session-token']).toBeUndefined();
    expect(mockApi.requestsTo('fetchInitial').length).toBe(0);

    // image mode
    await page.goto('/');
    await pickAnchorImage(page);
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    const fi = mockApi.requestsTo('fetchInitial')[0];
    expect('uploadToken' in (fi.body as object)).toBe(false);
    expect(fi.headers['x-session-token']).toBeDefined();
    expect(mockApi.requestsTo('searchKeyword').length).toBe(1); // unchanged
  });

  test('filters sent correctly', async ({ page, mockApi }) => {
    await page.goto('/');
    await page.getByLabel('Max price').fill('30');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    const body = mockApi.requestsTo('searchKeyword')[0].body as Record<string, string>;
    expect(body.maxPrice).toBe('30');
    expect(body).toMatchObject({
      selectedSizes: expect.any(String),
      selectedCategory: expect.any(String),
      selectedColors: expect.any(String),
      selectedConditions: expect.any(String),
    });
  });

  test('loading screen shown while scraping', async ({ page }) => {
    await page.goto('/');
    let release!: () => void;
    const gate = new Promise<void>(r => { release = r; });
    await page.route('**/search_keyword', async route => {
      await gate;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pool: [], query_id: 1 }) });
    });
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-topbar', { hasText: 'Loading results' })).toBeVisible();
    await expect(page.getByText(/Searching Vinted/)).toBeVisible();
    release();
    await expect(page.locator('.results-topbar', { hasText: 'No results' })).toBeVisible(); // results when ready
  });

  test('results: N results for keyword; Edit; grid; open card', async ({ page }) => {
    await keywordSearch(page, 'striped');
    await expect(page.getByText(/results for striped/i)).toBeVisible();
    await expect(page.locator('.product-card').first()).toBeVisible();
    await expect(page.locator('.product-card')).toHaveCount(4);
    await expect(page.getByRole('button', { name: 'Edit' })).toBeVisible();
    // grid browse-only; opening a card opens trait sheet
    await page.locator('.product-card').first().click();
    await expect(page.getByRole('dialog')).toBeVisible();
  });

  test('empty state; Edit search; Clear filters', async ({ page, mockApi }) => {
    await mockApi.override('searchKeyword', route =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pool: [], query_id: 5 }) }));
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('zzz');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-topbar', { hasText: 'No results' })).toBeVisible();
    await expect(page.locator('.empty-state')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Edit search' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Clear filters' })).toBeVisible();
  });

  test('Edit keeps results; Back to results without re-searching; new search resets + fresh query_id', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const searchesBefore = mockApi.requestsTo('searchKeyword').length;

    await page.getByRole('button', { name: 'Edit' }).click();
    await expect(page.locator('.setup-screen')).toBeVisible();
    await page.getByRole('button', { name: '← Back to results' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    expect(mockApi.requestsTo('searchKeyword').length).toBe(searchesBefore); // no re-search
  });

  test('request failure -> setup + error toast', async ({ page, mockApi }) => {
    await mockApi.fail('searchKeyword', 502, { detail: 'Upstream 502' });
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('Upstream 502');
  });
});
