import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';
import type { SearchMode } from '../state/mode';
import SearchActionBar from './SearchActionBar';

// Uploads are single-flight: the picker must be unreachable while analysis runs, or two
// overlapping /analyze calls collapse into the one client-side session slot.

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

describe('SearchActionBar', () => {
  let container: HTMLDivElement | undefined;
  let root: Root | undefined;

  const render = (analyzing: boolean, mode: SearchMode = 'image') => {
    if (!root) {
      container = document.createElement('div');
      document.body.appendChild(container);
      root = createRoot(container);
    }
    const activeRoot = root;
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
      file: container.querySelector('input[type="file"]') as HTMLInputElement | null,
      keyword: container.querySelector('input[type="text"]') as HTMLInputElement | null,
      uploadTile: container.querySelector('.upload-zone-btn'),
      label: container.querySelector('label')?.textContent ?? '',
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

  it('hides the upload tile and file input but keeps the keyword input in keyword mode', () => {
    const { file, keyword, uploadTile, label } = render(false, 'keyword');
    expect(uploadTile).toBeNull();
    expect(file).toBeNull();
    expect(keyword?.value).toBe('striped');
    expect(label).toBe('Lookup keyword');
  });
});
