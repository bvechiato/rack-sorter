import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';
import { pickAnchorImage } from './upload';

test.describe('Error handling', () => {
  test('Show error toast if photo analysis fails and allow retry', async ({ page, mockApi }) => {
    await page.goto('/');
    await mockApi.fail('analyze', 500, { detail: 'analysis crashed' });
    await pickAnchorImage(page);
    await expect(page.getByRole('alert')).toContainText('analysis crashed');
    await expect(page.locator('.upload-image-set .image-forward')).toBeVisible(); // not rolled back

    // retry: clear error; allow success
    const analyzeCount = mockApi.requestsTo('analyze').length; // 1 failed attempt already
    await page.getByRole('button', { name: 'Dismiss' }).click();
    await page.unroute('**/analyze');
    // default canned route was registered first; re-add success after unroute -> re-register mock
    await mockApi.override('analyze', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      upload_id: 101,
      analysis: { archetype: 'striped tee', classified_tags: ['striped tee'], colour_archetype: 'Blue', colour_classified_tags: [], category_archetype: 'Tops & t-shirts' },
    }) }));
    await page.locator('input[type="file"]').setInputFiles('test/e2e/fixtures/anchor.png');
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(analyzeCount + 1); // retry actually fired
    // success now applies: no error + suggestions appear
    await expect(page.getByRole('alert')).toHaveCount(0);
    await expect(page.locator('.keyword-suggestions .keyword-chip').first()).toBeVisible();
  });

  test('Show dismissible error toast when search fails', async ({ page, mockApi }) => {
    await mockApi.fail('searchKeyword', 502, { detail: 'Upstream 502' });
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('Upstream 502');
    await page.getByRole('button', { name: 'Dismiss' }).click();
    await expect(page.getByRole('alert')).toHaveCount(0);
  });

  test('Return to setup with error toast if image search fails', async ({ page, mockApi }) => {
    await mockApi.fail('fetchInitial', 500, { detail: 'image search failed' });
    await page.goto('/');
    await pickAnchorImage(page);
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('image search failed');
  });

  test('Show error toast if rating fails without faking success', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await mockApi.fail('rerankBatch', 500, { detail: 'Vector calculation error' });
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.locator('.toast-error')).toContainText('Vector calculation error');
    // app rolls back to setup on REQUEST_FAILED; no fake rerank applied
    await expect(page.locator('.setup-screen')).toBeVisible();
  });

  test('Reopen undo confirmation with error if undo request fails', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await mockApi.setLastFeedback({ item_url: 'https://www.vinted.fr/items/1001', feedback_type: 'MORE', concept: null, aesthetic: null });
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.getByText(/Undo last rating/)).toBeVisible();

    await mockApi.fail('undoFeedback', 500, { detail: 'undo broke' });
    await page.getByRole('button', { name: 'Undo', exact: true }).click();
    await page.getByRole('button', { name: 'Confirm', exact: true }).click();
    await expect(page.locator('.toast-error')).toContainText('undo broke');
    // confirmation reopened for retry/cancel
    await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible();
  });

  test('Handle missing undo history and trait-profile errors gracefully', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped'); // default /feedback/last -> 404
    await expect(page.getByText(/ratings until new results/)).toBeVisible();

    // trait profile failure -> axes unavailable, sheet still works
    await mockApi.fail('traitProfile', 500, { detail: 'no vectors' });
    await openFirstCard(page);
    await page.getByRole('button', { name: /Trait axes/ }).click();
    await expect(page.getByText(/Axes unavailable/)).toBeVisible();
    await expect(page.locator('.trait-sheet')).toBeVisible();
  });
});
