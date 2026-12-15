import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import BrandExcludeBar from '../../src/components/BrandExcludeBar';

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe('BrandExcludeBar', () => {
  let container: HTMLDivElement | undefined;
  let root: Root | undefined;

  const mount = (props: {
    open: boolean;
    excludedBrands: string[];
    onToggleBrand?: (brand: string) => void;
    onClearAll?: () => void;
  }) => {
    container = document.createElement('div');
    document.body.appendChild(container);
    root = createRoot(container);
    const activeRoot = root;
    act(() => {
      activeRoot.render(
        <BrandExcludeBar
          open={props.open}
          excludedBrands={props.excludedBrands}
          onToggleBrand={props.onToggleBrand ?? vi.fn()}
          onClearAll={props.onClearAll ?? vi.fn()}
        />,
      );
    });
    return container;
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

  it('renders nothing when closed with no active exclusions', () => {
    const el = mount({ open: false, excludedBrands: [] });
    expect(el.firstChild).toBeNull();
  });

  it('keeps active exclusion chips visible when collapsed and supports removal / clear all', () => {
    const onToggleBrand = vi.fn();
    const onClearAll = vi.fn();
    const el = mount({
      open: false,
      excludedBrands: ['Shein', 'Primark'],
      onToggleBrand,
      onClearAll,
    });

    const removeBtn = el.querySelector<HTMLButtonElement>('button[aria-label="Remove Shein exclusion"]');
    expect(removeBtn).not.toBeNull();
    act(() => { removeBtn!.click(); });
    expect(onToggleBrand).toHaveBeenCalledWith('Shein');

    const clearBtn = el.querySelector<HTMLButtonElement>('.brand-exclude-clear');
    expect(clearBtn).not.toBeNull();
    act(() => { clearBtn!.click(); });
    expect(onClearAll).toHaveBeenCalledTimes(1);
  });

  it('toggles presets, adds custom brands, and guards against duplicates', () => {
    const onToggleBrand = vi.fn();
    const el = mount({ open: true, excludedBrands: ['Shein'], onToggleBrand });

    const primarkBtn = Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Primark');
    expect(primarkBtn).toBeDefined();
    act(() => { primarkBtn!.click(); });
    expect(onToggleBrand).toHaveBeenCalledWith('Primark');

    const input = el.querySelector<HTMLInputElement>('.brand-exclude-input')!;
    const form = el.querySelector<HTMLFormElement>('.brand-exclude-form')!;
    const setNativeValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;

    act(() => {
      setNativeValue.call(input, 'shein');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    act(() => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(el.querySelector('.brand-exclude-error')?.textContent).toBe('"shein" is already excluded.');

    act(() => {
      setNativeValue.call(input, 'H&M');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    act(() => {
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(onToggleBrand).toHaveBeenCalledWith('H&M');
  });
});
