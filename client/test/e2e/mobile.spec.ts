import { devices } from '@playwright/test';
import { test, expect } from './fixtures';
import { keywordSearch, openFirstCard } from './flow';
import { pickAnchorImage } from './upload';

// Step 7: mobile viewport + touch (real app; only HTTP mocked).
test.use({ ...devices['Pixel 5'] });

test.describe('Mobile viewport', () => {
  test('Wrap reference photo, suggestions, and filters cleanly on mobile', async ({ page }) => {
    await page.goto('/');
    const vp = page.viewportSize();
    expect(vp?.width ?? 0).toBeLessThanOrEqual(420);
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.locator('.reference-row')).toBeVisible();
    await expect(page.getByRole('region', { name: 'Search filters' })).toBeVisible();
    await expect(page.locator('.keyword-wrapper input')).toBeVisible();
  });

  test('Search, open item sheet, and rate items on mobile touch screen', async ({ page, mockApi }) => {
    await keywordSearch(page, 'striped');
    await expect(page.locator('.product-card').first()).toBeVisible();
    await openFirstCard(page);
    await page.getByRole('button', { name: 'More like this' }).click();
    await expect(page.locator('.trait-sheet')).toHaveCount(0);
    await expect.poll(() => mockApi.requestsTo('rerankBatch').length).toBe(1);
    await expect(page.locator('.results-bottom')).toBeVisible();
  });

  test('Upload reference photo and open lightbox on mobile viewport', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    await expect(page.locator('.upload-image-set .image-forward')).toBeVisible();
    await page.locator('.upload-image-set .image-forward').click();
    await expect(page.getByRole('dialog', { name: 'Uploaded image preview' })).toBeVisible();
    await page.getByRole('button', { name: 'Close preview' }).click();
  });
});
