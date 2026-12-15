import { test, expect } from './fixtures';

/**
 * Step 5: prove the harness. App boots on setup with no backend; only HTTP is mocked.
 */
test.describe('Smoke', () => {
  test('Initial setup screen with upload, keyword, and filters', async ({ page, mockApi }) => {
    await page.goto('/');

    // staged-wizard setup screen
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Find something like it.' })).toBeVisible();

    // no mode tabs
    await expect(page.getByRole('tab')).toHaveCount(0);

    // upload tile + keyword field
    await expect(page.getByRole('button', { name: 'Upload image' })).toBeVisible();
    await expect(page.locator('.keyword-wrapper input')).toBeVisible();

    // five filters always visible; one apply button
    const filters = page.getByRole('region', { name: 'Search filters' });
    await expect(filters).toBeVisible();
    await expect(filters.getByLabel('Category')).toBeVisible();
    await expect(filters.getByLabel('Max price')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Search Vinted' })).toHaveCount(1);

    // no backend: nothing called on boot (HTTP layer is the only mock)
    expect(mockApi.requests.length).toBe(0);
  });
});
