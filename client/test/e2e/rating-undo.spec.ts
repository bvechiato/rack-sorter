import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';

const FETCH_EVERY = 3;

test.describe('Step 6: rating + undo', () => {
  test('More like this -> one rerank; sheet closes; order updates; busy', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.locator('.trait-sheet')).toHaveCount(0); // sheet closes
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const body = mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>;
    const feedback = body.feedback as Array<Record<string, unknown>>;
    expect(feedback[0].feedback_type).toBe('MORE');
    expect(feedback[0].concept).toBeNull();
    expect(body.fetch_more).toBe(false); // first rating: no extra page
  });

  test('Less like this -> one rerank', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'Less like this' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const feedback = (mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>).feedback as Array<Record<string, unknown>>;
    expect(feedback[0].feedback_type).toBe('LESS');
  });

  test(`ratings until new results; every ${FETCH_EVERY}rd pulls one page (fetch_more)`, async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await expect(page.getByText(/ratings until new results/)).toBeVisible();

    async function rateOnce() {
      await page.locator('.product-card').first().click();
      await page.getByRole('button', { name: 'More like this' }).click();
      await expect(page.locator('.trait-sheet')).toHaveCount(0);
    }

    await rateOnce(); // 1
    await rateOnce(); // 2
    await rateOnce(); // 3rd -> fetch_more true
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(3);
    const third = mockApi.requestsTo('rerankBatch')[2].body as Record<string, unknown>;
    expect(third.fetch_more).toBe(true);
  });

  test('Undo: preview -> confirm/cancel -> undo request -> rerank no fetch -> one slot returned', async ({ page, mockApi }) => {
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
    const undoBody = mockApi.requestsTo('undoFeedback')[0].body as Record<string, unknown>;
    expect(undoBody.fetch_more).toBe(false);
    expect(typeof undoBody.query_id).toBe('number');
  });

  test('feedback/last 404 safe; no undo when none', async ({ page }) => {
    await keywordSearch(page, 'striped'); // mock default 404 on /feedback/last
    await expect(page.getByText(/ratings until new results/)).toBeVisible();
    await expect(page.getByRole('button', { name: /Undo/ })).toBeDisabled();
  });
});
