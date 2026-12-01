import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { SearchMode } from '../state/mode';
import ModeTabs from './ModeTabs';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

describe('ModeTabs', () => {
  let container: HTMLDivElement | undefined;
  let root: Root | undefined;

  const render = (mode: SearchMode, onChange: (value: SearchMode) => void, disabled = false) => {
    if (!root) {
      container = document.createElement('div');
      document.body.appendChild(container);
      root = createRoot(container);
    }
    const activeRoot = root;
    act(() => {
      activeRoot.render(<ModeTabs mode={mode} onChange={onChange} disabled={disabled} />);
    });
    return Array.from(container.querySelectorAll('[role="tab"]')) as HTMLButtonElement[];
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

  it('marks the active tab and reports the other tab as a click', () => {
    const onChange = vi.fn();
    const [image, keyword] = render('image', onChange);
    expect(image.getAttribute('aria-selected')).toBe('true');
    expect(keyword.getAttribute('aria-selected')).toBe('false');

    act(() => keyword.click());
    expect(onChange).toHaveBeenCalledWith('keyword');
  });

  it('disables both tabs while a request is in flight', () => {
    expect(render('keyword', vi.fn(), true).every(tab => tab.disabled)).toBe(true);
  });

  it('shows the caption for the selected mode', () => {
    render('image', vi.fn());
    expect(container?.querySelector('.mode-caption')?.textContent).toContain('photo');

    render('keyword', vi.fn());
    expect(container?.querySelector('.mode-caption')?.textContent).toContain('what you call it');
  });
});
