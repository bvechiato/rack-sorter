import { useEffect } from 'react';
import type { RefObject } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function isFocusableAndVisible(el: HTMLElement): boolean {
  if (el.hasAttribute('disabled')) return false; // also excludes disabled elements that carry a tabindex
  if (el.hidden) return false;
  if (el.getAttribute('aria-hidden') === 'true') return false;
  if (el.closest('[aria-hidden="true"]')) return false; // any ancestor hiding its subtree
  if (el.getAttribute('tabindex') === '-1') return false; // not a tab stop (also excluded in selector)
  if (el.getClientRects().length === 0) return false; // display:none / detached / zero-box
  if (window.getComputedStyle(el).visibility === 'hidden') return false; // visibility:hidden
  return true;
}

/**
 * Trap Tab focus inside a dialog container while `active`:
 * - Tab / Shift+Tab wrap; `preventDefault`.
 * - Focus that isn't inside the container is pulled back in.
 * - Disabled, hidden, `aria-hidden`, and zero-box elements are skipped.
 * - `[tabindex=-1]` container itself is not a tab stop.
 * Complements Esc + focus-return; does **not** move focus itself or handle Esc
 * (callers focus in/out; `Escape` is handled separately and isn't intercepted).
 */
export function useFocusTrap(ref: RefObject<HTMLElement | null>, active = true): void {
  useEffect(() => {
    if (!active) return;
    const node = ref.current;
    if (!node) return;

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const items = Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(isFocusableAndVisible);

      if (items.length === 0) {
        event.preventDefault();
        node.focus();
        return;
      }

      const first = items[0];
      const last = items[items.length - 1];
      const activeEl = document.activeElement as HTMLElement | null;
      const inside = !!activeEl && node.contains(activeEl);

      if (!inside) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }
      if (event.shiftKey && activeEl === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && activeEl === last) {
        event.preventDefault();
        first.focus();
      }
    };

    node.addEventListener('keydown', onKeyDown);
    return () => node.removeEventListener('keydown', onKeyDown);
  }, [ref, active]);
}
