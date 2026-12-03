import type { Page } from '@playwright/test';
import { pickAnchorImage } from './upload';

export const SEARCH_BUTTON = 'Search Vinted';

/** keyword-only search to results */
export async function keywordSearch(page: Page, keyword = 'striped'): Promise<void> {
  await page.goto('/');
  await page.locator('.keyword-wrapper input').fill(keyword);
  await page.getByRole('button', { name: SEARCH_BUTTON }).click();
  await page.locator('.results-screen').waitFor();
}

/** image-anchored search to results (committed test image + mocked /analyze + /fetch_initial) */
export async function imageSearch(page: Page): Promise<void> {
  await page.goto('/');
  await pickAnchorImage(page);
  await page.getByRole('button', { name: SEARCH_BUTTON }).click();
  await page.locator('.results-screen').waitFor();
}

/** open first card -> trait sheet */
export async function openFirstCard(page: Page): Promise<void> {
  await page.locator('.product-card').first().click();
  await page.locator('.trait-sheet').waitFor();
}
