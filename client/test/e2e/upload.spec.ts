import { test, expect } from './fixtures';
import { FILE_INPUT, dropAnchorImage, pickAnchorImage, pickFile } from './upload';

const PNG_DATA_URL = /^url\("?data:image\/png;base64,/;

test.describe('Step 4: deterministic test image + real file input + drag & drop', () => {
  test('committed image picked via real input; real FileReader; original preserved', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickAnchorImage(page);

    // Real FileReader -> in-app preview (original local photo; no re-encoding)
    const tile = page.locator('.upload-image-set .image-forward');
    await expect(tile).toBeVisible();
    const bg = await tile.evaluate(el => (el as HTMLElement).style.backgroundImage);
    expect(bg).toMatch(PNG_DATA_URL);

    // Real app wiring: POST /analyze multipart with the file; canned analysis applied
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(1);
    const analyzeReq = mockApi.requestsTo('analyze')[0];
    expect(analyzeReq.rawBody ?? '').toContain('name="file"');
    expect(analyzeReq.rawBody ?? '').toContain('filename="anchor.png"');
    // keyword auto-filled from analysis; keyword field hidden once image + keyword present
    await expect(page.locator('.keyword-wrapper')).toHaveCount(0);
  });

  test('drag & drop an image onto the tile (real DataTransfer)', async ({ page, mockApi }) => {
    await page.goto('/');
    await dropAnchorImage(page);
    await expect(page.locator('.upload-image-set .image-forward')).toBeVisible();
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(1);
  });

  test('rejects a non-image file: no /analyze, no preview, error surfaced', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickFile(page, { name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hello') });
    await expect(page.getByRole('alert')).toContainText('Please choose an image file');
    await expect(page.locator('.upload-image-set')).toHaveCount(0);
    expect(mockApi.requestsTo('analyze').length).toBe(0);
  });

  test('rejects an empty image file', async ({ page, mockApi }) => {
    await page.goto('/');
    await pickFile(page, { name: 'empty.png', mimeType: 'image/png', buffer: Buffer.alloc(0) });
    await expect(page.getByRole('alert')).toContainText('The selected image is empty');
    expect(mockApi.requestsTo('analyze').length).toBe(0);
  });

  test('rejects an image over the 10 MB limit', async ({ page, mockApi }) => {
    await page.goto('/');
    const big = Buffer.alloc(10 * 1024 * 1024 + 1, 1);
    await pickFile(page, { name: 'big.png', mimeType: 'image/png', buffer: big });
    await expect(page.getByRole('alert')).toContainText('Image is too large (max 10 MB)');
    expect(mockApi.requestsTo('analyze').length).toBe(0);
  });

  test('re-picking the same file fires analysis again', async ({ page, mockApi }) => {
    await page.goto('/');
    const input = page.locator(FILE_INPUT);
    await input.setInputFiles('test/e2e/fixtures/anchor.png');
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(1);
    await input.setInputFiles('test/e2e/fixtures/anchor.png');
    await expect.poll(() => mockApi.requestsTo('analyze').length).toBe(2);
  });

  test('re-picking is disabled while analyzing', async ({ page }) => {
    await page.goto('/');
    // Hold POST /analyze open to observe the in-progress state.
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/analyze', async route => {
      await gate;
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          upload_id: 101,
          analysis: {
            archetype: 'striped tee',
            classified_tags: ['striped'],
            colour_archetype: 'Blue',
            colour_classified_tags: [],
            category_archetype: 'Tops & t-shirts',
          },
        }),
      });
    });

    const input = page.locator(FILE_INPUT);
    await input.setInputFiles('test/e2e/fixtures/anchor.png');

    await expect(page.getByText(/Analyzing image/)).toBeVisible();
    await expect(input).toBeDisabled();
    await expect(page.locator('.replace-btn')).toBeDisabled();

    release();
    await expect(page.getByText(/Analyzing image/)).toHaveCount(0);
  });
});
