/**
 * Keyboard and screen-reader focus for a modal dialog:
 *
 * - on opening, focus moves into the dialog (to `initial`, else its first control);
 * - everything behind it is `inert` (not focusable, clickable or read out) until it closes;
 * - Tab and Shift+Tab cycle through the dialog's controls only, never behind it; focus that
 *   still lands outside (a browser without `inert`) is moved back in;
 * - Escape calls `onEscape` (when given), also while focus is on the page itself;
 * - on closing, focus returns to where it was before the dialog opened (or to the main content
 *   when that control is gone).
 */
import { useEffect, useRef, type KeyboardEvent, type RefObject } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * Marks every element beside the dialog's branch, from the dialog up to the body, `inert`;
 * returns them, so only those are released afterwards.
 */
function makeRestInert(node: HTMLElement): Element[] {
  const made: Element[] = [];
  for (let el: Element = node; el.parentElement !== null && el !== document.body;) {
    const parent: HTMLElement = el.parentElement;
    for (const sibling of Array.from(parent.children)) {
      if (sibling !== el && !sibling.hasAttribute('inert') && sibling.tagName !== 'SCRIPT') {
        sibling.setAttribute('inert', '');
        made.push(sibling);
      }
    }
    el = parent;
  }
  return made;
}

export function useDialogFocus(
  dialog: RefObject<HTMLElement | null>,
  options: {
    readonly initial?: RefObject<HTMLElement | null>;
    readonly onEscape?: (() => void) | undefined;
  } = {},
): (e: KeyboardEvent<HTMLElement>) => void {
  const { initial } = options;
  const onEscape = useRef(options.onEscape);
  useEffect(() => {
    onEscape.current = options.onEscape;
  });

  useEffect(() => {
    const node = dialog.current;
    const before = document.activeElement;
    const first = initial?.current ?? node?.querySelector<HTMLElement>(FOCUSABLE);
    first?.focus();
    const made = node === null ? [] : makeRestInert(node);
    const inside = (target: EventTarget | null): boolean =>
      node !== null && target instanceof Node && node.contains(target);
    const onFocusIn = (e: FocusEvent): void => {
      if (node !== null && !inside(e.target)) {
        (initial?.current ?? node.querySelector<HTMLElement>(FOCUSABLE))?.focus();
      }
    };
    // Keys inside the dialog go to its own handler; this catches those from anywhere else.
    const onKey = (e: globalThis.KeyboardEvent): void => {
      if (e.key === 'Escape' && !inside(e.target) && onEscape.current !== undefined) {
        e.preventDefault();
        onEscape.current();
      }
    };
    document.addEventListener('focusin', onFocusIn);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('focusin', onFocusIn);
      document.removeEventListener('keydown', onKey);
      for (const el of made) {
        el.removeAttribute('inert');
      }
      if (before instanceof HTMLElement && before.isConnected) {
        before.focus();
      }
      // What opened the dialog may go with it (its question closes): then the main content
      // takes focus, not the start of the page.
      requestAnimationFrame(() => {
        const now = document.activeElement;
        const another = document.querySelector('[role="dialog"][aria-modal="true"]') !== null;
        if (!another && (now === null || now === document.body)) {
          document.getElementById('main')?.focus();
        }
      });
    };
  }, [dialog, initial]);

  return (e) => {
    if (e.key === 'Escape' && onEscape.current !== undefined) {
      e.preventDefault();
      onEscape.current();
      return;
    }
    if (e.key !== 'Tab' || dialog.current === null) {
      return;
    }
    const controls = [...dialog.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = controls[0];
    const last = controls[controls.length - 1];
    if (first === undefined || last === undefined) {
      e.preventDefault();
      return;
    }
    const active = document.activeElement;
    if (e.shiftKey && (active === first || !dialog.current.contains(active))) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (active === last || !dialog.current.contains(active))) {
      e.preventDefault();
      first.focus();
    }
  };
}
