import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';

test.describe('Rating & undo', () => {
  test('Rate an item "More like this" to rerank results', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.locator('.trait-sheet')).toHaveCount(0); // sheet closes
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const body = mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>;
    const feedback = body.feedback as Array<Record<string, unknown>>;
    expect(feedback[0].feedback_type).toBe('MORE');
    expect(feedback[0].concept).toBeNull();
    expect(mockApi.requestsTo('fetchMore').length).toBe(0); // first rating: no background fetch
  });

  test('Rate an item "Less like this" to rerank results', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'Less like this' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const feedback = (mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>).feedback as Array<Record<string, unknown>>;
    expect(feedback[0].feedback_type).toBe('LESS');
  });

  test('Prefetch more results in the background and surface them on the next rating', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await expect(page.getByText('3 ratings until new results')).toBeVisible();

    async function rateOnce() {
      await page.locator('.product-card').first().click();
      await page.getByRole('button', { name: 'More like this' }).click();
      await expect(page.locator('.trait-sheet')).toHaveCount(0);
    }

    await rateOnce(); // 1st rating: no background fetch yet
    expect(mockApi.requestsTo('fetchMore').length).toBe(0);

    await rateOnce(); // 2nd rating: fires background POST /fetch_more in parallel
    await expect.poll(() => mockApi.requestsTo('fetchMore').length).toBe(1);

    // Hold the 3rd rerank briefly so we can verify the status text describes what's happening.
    let releaseRerank!: () => void;
    const gate = new Promise<void>(resolve => { releaseRerank = resolve; });
    await mockApi.override('rerankBatch', async route => {
      await gate;
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ pool: [], token: 'rs_e2e_session' }) });
    });

    await page.locator('.product-card').first().click();
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.getByText('Refreshing with new results…')).toBeVisible();
    releaseRerank();
    await expect(page.getByText('Refreshing with new results…')).toHaveCount(0);
  });

  test('Ignore background fetch-more errors without blocking or breaking ratings', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await mockApi.fail('fetchMore', 503, { detail: 'vinted unavailable' });

    async function rateOnce() {
      await page.locator('.product-card').first().click();
      await page.getByRole('button', { name: 'More like this' }).click();
      await expect(page.locator('.trait-sheet')).toHaveCount(0);
    }

    await rateOnce();
    await rateOnce(); // triggers failing POST /fetch_more
    await expect.poll(() => mockApi.requestsTo('fetchMore').length).toBe(1);
    await expect(page.locator('.toast-error')).toHaveCount(0);
    await expect(page.locator('.product-card').first()).toBeVisible();
  });

  test('Undo the last rating with confirmation preview', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);

    // GET /feedback/last -> last event (mocked); undo bar preview
    await mockApi.setLastFeedback({ item_url: 'https://www.vinted.fr/items/1001', feedback_type: 'MORE', concept: null, aesthetic: null });
    // trigger a rerank to re-fetch feedback/last OR rely on post-rerank fetch; reopen+rate again:
    await page.locator('.product-card').first().click();
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.getByText(/Undo last rating/)).toBeVisible();

    // Cancel keeps preview
    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await expect(page.getByRole('alert')).toContainText('Confirm undo');
    await page.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByText(/Undo last rating/)).toBeVisible();

    // Confirm -> POST /undo_feedback, no fetch_more
    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await page.getByRole('button', { name: 'Confirm', exact: true }).click();
    await expect.poll(() => mockApi.requestsTo('undoFeedback').length).toBe(1);
    const undo = mockApi.requestsTo('undoFeedback')[0];
    expect(undo.body).toEqual({});
    expect(undo.headers['x-session-token']).toBeDefined();
  });

  test('Disable Undo button when no ratings have been made yet', async ({ page }) => {
    await keywordSearch(page, 'striped'); // mock default 404 on /feedback/last
    await expect(page.getByText(/ratings until new results/)).toBeVisible();
    await expect(page.getByRole('button', { name: /Undo/ })).toBeDisabled();
  });
});
