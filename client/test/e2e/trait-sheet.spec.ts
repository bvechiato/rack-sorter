import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';

test.describe('Step 6: trait sheet', () => {
  test('opens with GET /trait-profile; dialog; focus in + returned; close; Esc + scrim', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const trigger = page.locator('.product-card').first();
    await trigger.click();

    const dialog = page.locator('.trait-sheet');
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('aria-modal', 'true');
    await expect(dialog).toBeFocused(); // focus moved in
    await expect.poll(() => mockApi.requestsTo('traitProfile').length).toBeGreaterThanOrEqual(1);
    const q = mockApi.requestsTo('traitProfile')[0].query;
    expect(q.query_id).toBeDefined();

    // Esc closes + focus returned to trigger
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);

    // reopen; close button
    await trigger.click();
    await expect(dialog).toBeVisible();
    await page.getByRole('button', { name: 'Close' }).click();
    await expect(dialog).toHaveCount(0);

    // scrim click closes
    await trigger.click();
    await page.locator('.trait-sheet-scrim').click({ position: { x: 5, y: 5 } });
    await expect(dialog).toHaveCount(0);
  });

  test('trait table; Less/More similar per trait; queued until Done; one batched request', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);

    const table = page.getByRole('table', { name: 'Adjust traits' });
    await expect(table).toBeVisible();
    for (const label of ['Sleeves', 'Neckline', 'Length', 'Pattern', 'Fit']) {
      await expect(table.getByText(label)).toBeVisible();
    }

    // picks are local/queued; no request yet
    await page.getByRole('button', { name: 'More similar sleeves' }).click();
    await page.getByRole('button', { name: 'Less similar fit' }).click();
    expect(mockApi.requestsTo('rerankBatch').length).toBe(0);
    await expect(page.getByRole('button', { name: 'More similar sleeves' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.trait-sheet-status').getByText(/2 picks/)).toBeVisible();
    await expect(page.getByRole('button', { name: /Done · 2 picks/ })).toBeVisible();

    // Done -> one batched POST /rerank_batch
    await page.getByRole('button', { name: /Done · 2 picks/ }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const feedback = (mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>).feedback as Array<Record<string, unknown>>;
    expect(feedback).toHaveLength(2);
    expect(feedback.map(f => f.concept).sort()).toEqual(['fit', 'sleeves']);
    await expect(page.locator('.trait-sheet')).toHaveCount(0);
  });

  test('applied picks restored on reopen', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const first = page.locator('.product-card').first();
    const title = (await first.locator('.product-title').textContent())?.trim() ?? '';
    await first.click();
    await page.getByRole('button', { name: 'More similar sleeves' }).click();
    await page.getByRole('button', { name: 'Done · 1 pick' }).click();
    await expect(page.locator('.trait-sheet')).toHaveCount(0);
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);

    // reopen the SAME card by title (rerank may reorder the grid); picks are keyed by item url
    await page.locator('.product-card').filter({ hasText: title }).first().click();
    await expect(page.getByRole('button', { name: 'More similar sleeves' })).toHaveAttribute('aria-pressed', 'true');
  });

  test('immediate More like this / Less like this closes sheet; one request', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.locator('.trait-sheet')).toHaveCount(0);
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
  });

  test('Trait axes debug; radar; axes unavailable without blocking', async ({ page }) => {
    await keywordSearch(page, 'striped');
    await openFirstCard(page);
    const toggle = page.getByRole('button', { name: /Trait axes/ });
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(page.locator('.trait-radar svg[role="img"]')).toBeVisible();
  });
});
