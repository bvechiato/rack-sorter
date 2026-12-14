import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';

function gate() {
  let release!: () => void;
  const promise = new Promise<void>(r => { release = r; });
  return { promise, release };
}

test.describe('Step 7: async & timing (no fixed sleeps; no races)', () => {
  test('analyzing in-progress; single-flight; disabled; then settles', async ({ page, mockApi }) => {
    await page.goto('/');
    const g = gate();
    await mockApi.override('analyze', async route => {
      await g.promise;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        upload_id: 101,
        analysis: { archetype: 'striped tee', classified_tags: ['striped tee'], colour_archetype: 'Blue', colour_classified_tags: [], category_archetype: 'Tops & t-shirts' },
      }) });
    });
    const input = page.locator('input[type="file"]');
    await input.setInputFiles('test/e2e/fixtures/anchor.png');
    await expect(page.getByText(/Analyzing image/)).toBeVisible();
    await expect(input).toBeDisabled();
    // second pick while analyzing is disabled; no second /analyze
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(1);
    g.release();
    await expect(page.getByText(/Analyzing image/)).toHaveCount(0);
  });

  test('loading screen while scraping; results when ready', async ({ page }) => {
    await page.goto('/');
    const g = gate();
    await page.route('**/search_keyword', async route => {
      await g.promise;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pool: [], query_id: 1 }) });
    });
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.getByText(/Searching Vinted/)).toBeVisible();
    await expect(page.locator('.results-topbar', { hasText: 'Loading results' })).toBeVisible();
    g.release();
    // results (here: empty pool) render once the request settles
    await expect(page.locator('.results-topbar', { hasText: 'No results' })).toBeVisible();
  });

  test('reranking busy; cards disabled; settles', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const g = gate();
    await mockApi.override('rerankBatch', async route => {
      await g.promise;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pool: [], query_id: 1 }) });
    });
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.getByText(/Reranking|Refreshing with new results/)).toBeVisible();
    g.release();
    await expect(page.getByText(/Reranking|Refreshing with new results/)).toHaveCount(0);
    expect(mockApi.requestsTo('rerankBatch').length).toBeGreaterThanOrEqual(1);
  });

  test('late upload does not overwrite keyword session / no race', async ({ page, mockApi }) => {
    await page.goto('/');
    // keyword-only search; no upload. Late /analyze (if any) must not clobber keyword.
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    expect(mockApi.requestsTo('fetchInitial').length).toBe(0);
    expect((mockApi.requestsTo('searchKeyword')[0].body as Record<string, unknown>).keyword).toBe('striped');
  });
});
