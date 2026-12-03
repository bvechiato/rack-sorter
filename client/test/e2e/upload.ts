import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Page } from '@playwright/test';

/** Committed tiny deterministic 1x1 PNG; real FileReader; no network. */
export const ANCHOR_IMAGE_PATH = join(process.cwd(), 'test', 'e2e', 'fixtures', 'anchor.png');

export const FILE_INPUT = 'input[type="file"]';
export const UPLOAD_TILE = '.upload-c3';

export function anchorPngBuffer(): Buffer {
  return readFileSync(ANCHOR_IMAGE_PATH);
}

/** Real `<input type=file>` selection with the committed test image. */
export async function pickAnchorImage(page: Page, selector: string = FILE_INPUT): Promise<void> {
  await page.locator(selector).setInputFiles(ANCHOR_IMAGE_PATH);
}

/** Real `<input type=file>` selection with an in-memory file (non-image / empty / large / custom). */
export async function pickFile(
  page: Page,
  file: { name: string; mimeType: string; buffer: Buffer },
  selector: string = FILE_INPUT,
): Promise<void> {
  await page.locator(selector).setInputFiles(file);
}

/** Real drag & drop of a file onto the upload tile (constructs a DataTransfer in-page). */
export async function dropAnchorImage(page: Page, selector: string = UPLOAD_TILE): Promise<void> {
  await dropFile(page, selector, { name: 'anchor.png', mimeType: 'image/png', buffer: anchorPngBuffer() });
}

export async function dropFile(
  page: Page,
  selector: string,
  file: { name: string; mimeType: string; buffer: Buffer },
): Promise<void> {
  const dataTransfer = await page.evaluateHandle(
    ({ name, mimeType, base64 }) => {
      const dt = new DataTransfer();
      const bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
      dt.items.add(new File([bytes], name, { type: mimeType }));
      return dt;
    },
    { name: file.name, mimeType: file.mimeType, base64: file.buffer.toString('base64') },
  );
  await page.dispatchEvent(selector, 'drop', { dataTransfer });
}
