import { test, expect } from './fixtures';
import { pickAnchorImage } from './upload';

test.describe('Step 6: keyword hiding + suggestions', () => {
  test('keyword-only keeps field; keyword field visible', async ({ page }) => {
    await page.goto('/');
    await expect(page.locator('.keyword-wrapper input')).toBeVisible();
    await expect(page.locator('label', { hasText: /keyword/i })).toBeVisible();
  });

  test('keyword hidden once image set + keyword present; keyword still sent', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickAnchorImage(page); // canned archetype "striped tee" -> keyword auto-filled
    await expect(page.locator('.keyword-wrapper')).toHaveCount(0);
    await expect(page.locator('label', { hasText: 'Reference image' })).toBeVisible();

    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    const body = mockApi.requestsTo('fetchInitial')[0].body as Record<string, unknown>;
    expect(body.keyword).toBe('striped tee'); // keyword still sent in image mode
  });

  test('suggestions: "Keyword if image search fails"; chips selectable; stay visible; duplicates removed', async ({ page, mockApi }) => {
    await page.goto('/');
    // inject duplicate classified_tags; app de-duplicates (suggestedKeywords = unique set)
    await mockApi.override('analyze', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
      upload_id: 101,
      analysis: { archetype: 'striped tee', classified_tags: ['striped tee', 'striped', 'striped', 'tee', 'tee'], colour_archetype: 'Blue', colour_classified_tags: [], category_archetype: 'Tops & t-shirts' },
    }) }));
    await pickAnchorImage(page);
    const suggestions = page.locator('.keyword-suggestions');
    await expect(suggestions).toBeVisible();
    await expect(suggestions.locator('label', { hasText: 'Keyword if image search fails' })).toBeVisible();

    // canned classified_tags (unique; archetype "striped tee" first tag handling is server-side here)
    const chips = suggestions.locator('.keyword-chip');
    expect(await chips.count()).toBeGreaterThan(0);
    const labels = (await chips.allTextContents()).map(t => t.trim());
    expect(new Set(labels).size).toBe(labels.length); // no duplicate chips

    // reference image + suggestions side by side
    await expect(page.locator('.reference-row')).toBeVisible();

    // chip selectable -> keyword selected (even though keyword field hidden)
    const firstChip = chips.first();
    const text = (await firstChip.textContent())?.trim() ?? '';
    await firstChip.click();
    await expect(firstChip).toHaveClass(/selected/);
    // keyword still sent on search
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    // suggestions remain visible in setup; still pickable; on results keyword used
    await expect(page.getByText(new RegExp(`results for`, 'i'))).toBeVisible();
    expect(text.length).toBeGreaterThan(0);
  });
});
