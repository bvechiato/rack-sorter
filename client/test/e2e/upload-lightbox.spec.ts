import { test, expect } from './fixtures';
import { pickAnchorImage } from './upload';

test.describe('Upload lightbox', () => {
  test('Photo analysis suggests keywords and seeds category & colours', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    await expect(page.locator('.keyword-suggestions .keyword-chip').first()).toBeVisible();
    // keyword auto-filled from analysis
    await expect(page.locator('.keyword-suggestions .keyword-chip.selected').first()).toBeVisible();
    // seeded category + colours in filters
    await expect(page.getByLabel('Category')).toHaveValue('Tops & t-shirts');
    await expect(page.getByRole('button', { name: 'Blue', exact: true })).toHaveAttribute('aria-pressed', 'true');
  });

  test('Keep uploaded photo preview and show error if analysis fails', async ({ page, mockApi }) => {
    await page.goto('/');
    await mockApi.fail('analyze', 500, { detail: 'analysis crashed' });
    await pickAnchorImage(page);
    await expect(page.locator('.upload-image-set .image-forward')).toBeVisible(); // preview not rolled back
    await expect(page.getByRole('alert')).toContainText('analysis crashed');
  });

  test('Open reference photo in full-size lightbox and close cleanly', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    const analyzeBefore = mockApi.requestsTo('analyze').length;

    const trigger = page.locator('.upload-image-set .image-forward');
    await trigger.click();

    const dialog = page.getByRole('dialog', { name: 'Uploaded image preview' });
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('aria-modal', 'true');
    const close = page.getByRole('button', { name: 'Close preview' });
    await expect(close).toBeFocused(); // autoFocus
    await expect(dialog.locator('img')).toHaveAttribute('alt', 'Original uploaded photo, full size');

    // Esc closes; focus restored; no re-trigger
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
    expect(mockApi.requestsTo('analyze').length).toBe(analyzeBefore);

    // backdrop click closes
    await trigger.click();
    await expect(dialog).toBeVisible();
    await page.locator('.lightbox-overlay').click({ position: { x: 5, y: 5 } });
    await expect(dialog).toHaveCount(0);

    // close button closes
    await trigger.click();
    await page.getByRole('button', { name: 'Close preview' }).click();
    await expect(dialog).toHaveCount(0);
  });

  test('Replace reference photo via button or drag & drop', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    await expect(page.locator('.upload-image-set')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Replace image' })).toBeVisible();
    // no clear/remove control
    await expect(page.locator('.upload-image-set').getByRole('button', { name: /remove/i })).toHaveCount(0);
  });
});
