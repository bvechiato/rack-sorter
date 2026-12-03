import { test, expect } from './fixtures';
import { keywordSearch } from './flow';

test.describe('Step 6: style strip', () => {
  test('type phrase + Enter; immediate rerank; active token; not undoable', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    const input = page.locator('.style-input');
    await input.fill('minimalist');
    await input.press('Enter');
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const feedback = (mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>).feedback as Array<Record<string, unknown>>;
    expect(feedback[0].aesthetic).toBe('minimalist');
    expect(feedback[0].item_url).toBe('global'); // GLOBAL_FEEDBACK_ITEM_URL carrier
    // active token appears
    await expect(page.locator('.style-tokens').getByText('minimalist')).toBeVisible();
  });

  test('presets; aesthetic not undoable; remove token untoggles', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    // preset
    await page.getByRole('button', { name: 'less formal' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    // aesthetic events are not undoable (undo bar ignores them)
    await mockApi.setLastFeedback({ item_url: 'global', feedback_type: 'MORE', concept: null, aesthetic: 'less formal' });
    await page.locator('.product-card').first().click();
    await page.getByRole('button', { name: 'Close' }).click();
    await expect(page.getByText(/Undo last rating/)).toHaveCount(0);
    // active token + remove
    const token = page.locator('.style-tokens').getByRole('button', { name: 'Remove less formal' });
    await expect(token).toHaveAttribute('aria-pressed', 'true');
    await token.click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(2);
    // second call is untoggle (LESS)
    const second = (mockApi.requestsTo('rerankBatch')[1].body as Record<string, unknown>).feedback as Array<Record<string, unknown>>;
    expect(second[0].aesthetic).toBe('less formal');
  });
});
