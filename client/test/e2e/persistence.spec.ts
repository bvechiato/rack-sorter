import { test, expect } from './fixtures';

test.describe('Persistence', () => {
  test('Restore keyword and marketplace filters after page reload', async ({ page }) => {
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByLabel('Max price').fill('42');
    await page.getByRole('button', { name: 'M', exact: true }).click();
    await page.getByRole('button', { name: 'Good', exact: true }).click();
    await page.reload();

    await expect(page.locator('.keyword-wrapper input')).toHaveValue('striped');
    await expect(page.getByLabel('Max price')).toHaveValue('42');
    await expect(page.getByRole('button', { name: 'M', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: 'Good', exact: true })).toHaveAttribute('aria-pressed', 'true');

    // backing keys present
    const keys = await page.evaluate(() => Object.keys(localStorage));
    expect(keys).toEqual(expect.arrayContaining(['rs_keyword', 'rs_max_price', 'rs_size_id', 'rs_condition_id']));
  });

  test('Do not persist results, ratings, or search mode across reloads', async ({ page, mockApi }) => {
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    const searchesBeforeReload = mockApi.requestsTo('searchKeyword').length; // snapshot BEFORE reload
    await page.reload();
    // reload -> setup; results empty; no re-search on mount
    await expect(page.locator('.setup-screen')).toBeVisible();
    await expect(page.locator('.product-card')).toHaveCount(0);
    expect(mockApi.requestsTo('searchKeyword').length).toBe(searchesBeforeReload); // unchanged after reload
  });

  test('Start clean when storage is empty and restore saved filters', async ({ page }) => {
    await page.goto('/');
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(page.locator('.keyword-wrapper input')).toHaveValue('');
    await expect(page.getByLabel('Max price')).toHaveValue('');

    // seed via init script on next navigation
    await page.addInitScript(() => {
      localStorage.setItem('rs_keyword', 'seeded');
      localStorage.setItem('rs_max_price', '99');
      localStorage.setItem('rs_size_id', JSON.stringify(['4']));
      localStorage.setItem('rs_condition_id', JSON.stringify(['3']));
    });
    await page.reload();
    await expect(page.locator('.keyword-wrapper input')).toHaveValue('seeded');
    await expect(page.getByLabel('Max price')).toHaveValue('99');
    await expect(page.getByRole('button', { name: 'M', exact: true })).toHaveAttribute('aria-pressed', 'true');
  });
});
