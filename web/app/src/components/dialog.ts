/**
 * Keyboard and screen-reader focus for a modal dialog:
 *
 * - on opening, focus moves into the dialog (to `initial`, else its first control);
 * - Tab and Shift+Tab cycle through the dialog's controls only, never behind it;
 * - Escape calls `onEscape` (when given);
 * - on closing, focus returns to where it was before the dialog opened (or to the main content
 *   when that control is gone).
 */
import { useEffect, useRef, type KeyboardEvent, type RefObject } from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), ' +
  'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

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
    const before = document.activeElement;
    const first = initial?.current ?? dialog.current?.querySelector<HTMLElement>(FOCUSABLE);
    first?.focus();
    return () => {
      if (before instanceof HTMLElement && before.isConnected) {
        before.focus();
      }
      // What opened the dialog may go with it (its question closes): then the main content
      // takes focus, not the start of the page.
      requestAnimationFrame(() => {
        const now = document.activeElement;
        if (now === null || now === document.body) {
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
