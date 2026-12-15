import { test, expect } from './fixtures';
import { keywordSearch } from './flow';

test.describe('Brand exclusions', () => {
  test('Show brands on cards and exclude or restore brands from the results bar', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');

    // Brand is displayed on cards
    await expect(page.locator('.product-brand').first()).toHaveText('Shein');

    // Open the collapsible "Exclude brands" panel and toggle a preset
    await page.getByRole('button', { name: /Exclude brands/ }).click();
    await page.getByRole('button', { name: 'Shein', exact: true }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);

    const firstBody = mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>;
    const firstEvents = firstBody.feedback as Array<Record<string, unknown>>;
    expect(firstEvents[0]).toMatchObject({ item_url: 'global', feedback_type: 'LESS', brand: 'Shein' });

    // Add a custom brand via the free-text input
    const input = page.getByPlaceholder('Add brand…');
    await input.fill('H&M');
    await input.press('Enter');
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(2);

    // Collapse the panel — active exclusion chips remain visible
    await page.getByRole('button', { name: /Exclude brands/ }).click();
    await expect(page.getByRole('button', { name: 'Remove Shein exclusion' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Remove H&M exclusion' })).toBeVisible();

    // Remove one exclusion chip (sends MORE to restore)
    await page.getByRole('button', { name: 'Remove Shein exclusion' }).click();
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(3);
    await expect(page.getByRole('button', { name: 'Remove Shein exclusion' })).toHaveCount(0);
    const thirdEvents = (mockApi.requestsTo('rerankBatch')[2].body as Record<string, unknown>)
      .feedback as Array<Record<string, unknown>>;
    expect(thirdEvents[0]).toMatchObject({ feedback_type: 'MORE', brand: 'Shein' });

    // Remaining exclusion persists across reload and is sent on the next search
    await page.reload();
    await keywordSearch(page, 'striped');
    const searchReqs = mockApi.requestsTo('searchKeyword');
    const lastSearchBody = searchReqs[searchReqs.length - 1].body as Record<string, unknown>;
    expect(lastSearchBody.excludedBrands).toEqual(['H&M']);
  });

  test('Exclude a listing brand directly from the item sheet', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');

    await page.locator('.product-card').first().click();
    await expect(page.locator('.trait-sheet-brand')).toHaveText('Shein');
    await page.getByRole('button', { name: /Exclude all Shein/ }).click();

    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    const events = (mockApi.requestsTo('rerankBatch')[0].body as Record<string, unknown>)
      .feedback as Array<Record<string, unknown>>;
    expect(events[0]).toMatchObject({ feedback_type: 'LESS', brand: 'Shein' });
    await expect(page.getByRole('button', { name: 'Remove Shein exclusion' })).toBeVisible();
  });
});
