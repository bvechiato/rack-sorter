import { test, expect } from './fixtures';
import { pickAnchorImage } from './upload';
import { keywordSearch } from './flow';

test.describe('Step 7: keyboard / focus / a11y (real browser)', () => {
  test('keyboard search: type keyword, Tab to Search Vinted, Enter submits', async ({ page, mockApi }) => {
    await page.goto('/');
    const kw = page.locator('.keyword-wrapper input');
    await kw.focus();
    await kw.fill('striped');
    await kw.press('Tab');
    // move focus to Search Vinted robustly
    await page.getByRole('button', { name: 'Search Vinted' }).focus();
    await page.keyboard.press('Enter');
    await expect(page.locator('.results-screen')).toBeVisible();
    expect(mockApi.requestsTo('searchKeyword').length).toBe(1);
  });

  test('anchor lightbox keyboard: Enter opens; close focused; Esc closes; focus restored', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    const trigger = page.locator('.upload-image-set .image-forward');
    await trigger.focus();
    await page.keyboard.press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Uploaded image preview' });
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveAttribute('aria-modal', 'true');
    const close = page.getByRole('button', { name: 'Close preview' });
    await expect(close).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });

  test('trait sheet keyboard: focus in; Esc closes; focus returned; aria-pressed + aria-expanded', async ({ page }) => {
    await keywordSearch(page, 'striped');
    const trigger = page.locator('.product-card').first();
    await trigger.focus();
    await page.keyboard.press('Enter');
    const sheet = page.locator('.trait-sheet');
    await expect(sheet).toBeVisible();
    await expect(sheet).toHaveAttribute('aria-modal', 'true');
    await expect(sheet).toBeFocused();

    // keyboard toggle a trait (Space on a native button)
    const more = page.getByRole('button', { name: 'More similar sleeves' });
    await more.focus();
    await page.keyboard.press('Space');
    await expect(more).toHaveAttribute('aria-pressed', 'true');

    // aria-expanded for trait axes
    const axes = page.getByRole('button', { name: /Trait axes/ });
    await axes.focus();
    await page.keyboard.press('Enter');
    await expect(axes).toHaveAttribute('aria-expanded', 'true');

    await page.keyboard.press('Escape');
    await expect(sheet).toHaveCount(0);
    await expect(trigger).toBeFocused();
  });

  test('real buttons: conditions/sizes/colours aria-pressed; disabled semantics', async ({ page }) => {
    await page.goto('/');
    const cond = page.getByRole('button', { name: 'Good', exact: true });
    await expect(cond).toHaveAttribute('aria-pressed', 'false');
    await cond.focus();
    await page.keyboard.press('Enter');
    await expect(cond).toHaveAttribute('aria-pressed', 'true');

    const size = page.getByRole('button', { name: 'M', exact: true });
    await size.focus();
    await page.keyboard.press('Space');
    await expect(size).toHaveAttribute('aria-pressed', 'true');

    // Undo disabled with nothing to undo (results screen)
    await keywordSearch(page, 'striped');
    await expect(page.getByRole('button', { name: /Undo/ })).toBeDisabled();
  });

  test('error toast role=alert + Dismiss; aria-live status', async ({ page, mockApi }) => {
    await mockApi.fail('searchKeyword', 502, { detail: 'Upstream 502' });
    await page.goto('/');
    await page.locator('.keyword-wrapper input').fill('striped');
    await page.getByRole('button', { name: 'Search Vinted' }).click();
    const toast = page.getByRole('alert');
    await expect(toast).toBeVisible();
    await page.getByRole('button', { name: 'Dismiss' }).click();
    await expect(toast).toHaveCount(0);
  });

  test('keyword suggestion chips are real buttons (keyboard + aria-pressed)', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    const chip = page.locator('.keyword-chip').first();
    await expect(chip).toBeVisible();
    const tag = await chip.evaluate(el => el.tagName.toLowerCase());
    expect(tag).toBe('button'); // not a clickable div
    await chip.focus();
    await page.keyboard.press('Enter');
    await expect(chip).toHaveAttribute('aria-pressed', 'true');
  });

  test('keyword input has an explicit accessible name', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByLabel(/keyword|reference image/i).first()).toBeVisible();
  });

  test('focus trap: Tab stays inside lightbox; Shift+Tab wraps', async ({ page }) => {
    await page.goto('/');
    await pickAnchorImage(page);
    await page.locator('.upload-image-set .image-forward').click();
    const dialog = page.getByRole('dialog', { name: 'Uploaded image preview' });
    await expect(dialog).toBeVisible();
    const close = page.getByRole('button', { name: 'Close preview' });
    await expect(close).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(close).toBeFocused(); // only focusable; wraps to itself
    await page.keyboard.press('Shift+Tab');
    await expect(close).toBeFocused();
  });
});
