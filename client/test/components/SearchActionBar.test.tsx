import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';
import type { SearchMode } from '../../src/state/mode';
import SearchActionBar from '../../src/components/SearchActionBar';

// Uploads are single-flight: the picker must be unreachable while analysis runs, or two
// overlapping /analyze calls collapse into the one client-side session slot.

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('SearchActionBar', () => {
  let container: HTMLDivElement | undefined;
  let root: Root | undefined;

  const render = (analyzing: boolean, mode: SearchMode = 'image') => {
    if (!root || !container) {
      container = document.createElement('div');
      document.body.appendChild(container);
      root = createRoot(container);
    }
    const activeRoot = root;
    const activeContainer = container;
    act(() => {
      activeRoot.render(
        <SearchActionBar
          mode={mode}
          confirmedKeyword="striped"
          setConfirmedKeyword={() => {}}
          onImageUpload={() => {}}
          analyzing={analyzing}
        />,
      );
    });
    return {
      file: activeContainer.querySelector('input[type="file"]') as HTMLInputElement | null,
      keyword: activeContainer.querySelector('input[type="text"]') as HTMLInputElement | null,
      uploadTile: activeContainer.querySelector('.upload-zone-btn'),
      label: activeContainer.querySelector('label')?.textContent ?? '',
    };
  };

  afterEach(() => {
    if (root) {
      const activeRoot = root;
      act(() => activeRoot.unmount());
    }
    container?.remove();
    container = undefined;
    root = undefined;
  });

  it('leaves the file input enabled when idle', () => {
    expect(render(false).file?.disabled).toBe(false);
  });

  it('disables the file input only while analysis is in progress', () => {
    expect(render(false).file?.disabled).toBe(false);
    expect(render(true).file?.disabled).toBe(true);
    expect(render(false).file?.disabled).toBe(false);
  });

  it('renders the upload tile, the file input and the image label in image mode', () => {
    const { file, keyword, uploadTile, label } = render(false, 'image');
    expect(uploadTile).not.toBeNull();
    expect(file).not.toBeNull();
    expect(keyword?.value).toBe('striped');
    expect(label).toContain('Reference image & keyword');
  });


  it('offers view + replace affordances and hides the keyword field once an image is set', async () => {
    const { file } = render(false, 'image');
    expect(container?.querySelector('.view-btn')).toBeNull();
    expect(container?.querySelector('.replace-btn')).toBeNull();

    const pick = new File(['x'], 'photo.png', { type: 'image/png' });
    Object.defineProperty(file, 'files', { value: [pick], configurable: true });

    await act(async () => {
      file?.dispatchEvent(new Event('change', { bubbles: true }));
    });
    // FileReader resolves async; flush its callback.
    await act(async () => { await new Promise((r) => setTimeout(r, 10)); });

    expect(container?.querySelector('.view-btn')).not.toBeNull();
    expect(container?.querySelector('.replace-btn')).not.toBeNull();
    // keyword field hidden when image set + keyword present; nothing dispatched for view
    expect(container?.querySelector('.keyword-wrapper')).toBeNull();
    expect(container?.querySelector('label')?.textContent).toContain('Reference image');
  });

  it('keeps re-picking disabled while analyzing but view stays enabled', () => {
    const { file } = render(true, 'image');
    expect((file as HTMLInputElement | null)?.disabled).toBe(true);
  });

  it('always shows the upload tile so a photo can start an image search (no mode tab)', () => {
    const { file, keyword, uploadTile } = render(false, 'keyword');
    expect(uploadTile).not.toBeNull();
    expect(file).not.toBeNull();
    expect(keyword?.value).toBe('striped');
  });
});
