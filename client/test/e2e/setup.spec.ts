import { test, expect } from './fixtures';

test.describe('Step 6: setup', () => {
  test('no photo -> keyword-only search; keyword typing; keyword-only keeps field', async ({ page, mockApi }) => {
    await page.goto('/');
    await expect(page.locator('.keyword-wrapper input')).toBeVisible();
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();
    expect(mockApi.requestsTo('searchKeyword').length).toBe(1);
    expect(mockApi.requestsTo('analyze').length).toBe(0); // keyword-only never calls /analyze
    expect(mockApi.requestsTo('fetchInitial').length).toBe(0);
    expect((mockApi.requestsTo('searchKeyword')[0].body as Record<string, unknown>).keyword).toBe('striped');
  });

  test('filters always visible; filter body sent; Clear all resets', async ({ page, mockApi }) => {
    await page.goto('/');
    await expect(page.getByRole('region', { name: 'Search filters' })).toBeVisible();

    await page.getByLabel('Category').selectOption('Dresses');
    await page.getByLabel('Max price').fill('42');
    await page.getByRole('button', { name: 'M', exact: true }).click();       // size M value 4
    await page.getByRole('button', { name: 'Blue', exact: true }).click();   // colour
    await page.getByRole('button', { name: 'Good', exact: true }).click();   // condition
    await page.locator('.keyword-wrapper input').fill('dress');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.locator('.results-screen')).toBeVisible();

    const body = mockApi.requestsTo('searchKeyword')[0].body as Record<string, string>;
    expect(body.selectedCategory).toBe('Dresses');
    expect(body.maxPrice).toBe('42');
    expect(body.selectedSizes).toContain('4');
    expect(body.selectedColors).toContain('Blue');
    expect(body.selectedConditions).toContain('3');
  });

  test('invalid price cap blocked; missing keyword blocked; no request', async ({ page, mockApi }) => {
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByLabel('Max price').fill('-1');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.getByRole('alert')).toContainText('Enter a valid non-negative price cap');
    expect(mockApi.requestsTo('searchKeyword').length).toBe(0);

    await page.getByLabel('Max price').fill('');
    await page.locator('.keyword-wrapper input').fill('');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    await expect(page.getByRole('alert')).toContainText('Please provide or parse a lookup keyword first');
    expect(mockApi.requestsTo('searchKeyword').length).toBe(0);
  });

  test('Clear all resets filters', async ({ page }) => {
    await page.goto('/');
    await page.getByLabel('Max price').fill('42');
    await page.getByRole('button', { name: 'M', exact: true }).click();
    await page.getByRole('button', { name: 'Clear all' }).click();
    await expect(page.getByLabel('Max price')).toHaveValue('');
    await expect(page.getByRole('button', { name: 'M', exact: true })).toHaveAttribute('aria-pressed', 'false');
  });
});
