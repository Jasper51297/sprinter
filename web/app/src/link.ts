/**
 * Invite and recovery links: `#/invite/<token>` and `#/recover/<token>`. The token is in the URL
 * fragment, which browsers never send to a server.
 *
 * `captureLinks` runs first thing in `main.tsx`, before storage, the service worker or any
 * request. Whenever the address is such a link (at start, and on every later `hashchange`, as
 * when a link is pasted into an open tab), it replaces the current history entry with the route
 * alone (`#/signup` or `#/recover`), so the token leaves the address bar and the history: the
 * entry is replaced (`history.replaceState`), never pushed. Everything after the route is
 * removed, whatever it looks like. The token is the leading run of token characters (so a
 * trailing "." or ")" from an e-mail is dropped); when that run does not have the server's shape
 * (32–64 characters), the link counts as incomplete.
 *
 * The token stays in memory only, in the capture, until the screen that uses it is done with it
 * (`clear`). It is never stored, logged or put in a URL.
 */

export interface LinkToken {
  readonly kind: 'invite' | 'recovery';
  /** null: the link was incomplete or damaged. */
  readonly token: string | null;
}

export interface LinkCapture {
  /** The latest link read from the address; null when there is none (or it was cleared). */
  current(): LinkToken | null;
  subscribe(listener: () => void): () => void;
  /** Forget the token (after it was used, or when it is not for this browser's state). */
  clear(): void;
  /** Stop listening for links (tests). */
  dispose(): void;
}

const LINK = /^#\/(invite|recover)(?:\/(.*))?$/s;
const TOKEN_RUN = /^[A-Za-z0-9_-]*/;
export const LINK_TOKEN = /^[A-Za-z0-9_-]{32,64}$/;

/** Read a link from the address and replace the history entry with its route alone. */
export function takeLinkToken(win: Window): LinkToken | null {
  const match = LINK.exec(win.location.hash);
  if (match === null) {
    return null;
  }
  const kind = match[1] === 'invite' ? 'invite' : 'recovery';
  const rest = match[2];
  if (rest === undefined) {
    return null; // the route alone: nothing to take
  }
  win.history.replaceState(win.history.state, '', kind === 'invite' ? '#/signup' : '#/recover');
  let raw = rest;
  try {
    raw = decodeURIComponent(rest);
  } catch {
    // Not percent-encoded text: read it as it is.
  }
  const run = TOKEN_RUN.exec(raw)?.[0] ?? '';
  return { kind, token: LINK_TOKEN.test(run) ? run : null };
}

export function captureLinks(win: Window = window): LinkCapture {
  let held = takeLinkToken(win);
  const listeners = new Set<() => void>();
  const notify = (): void => listeners.forEach((l) => l());
  const onHashChange = (): void => {
    const found = takeLinkToken(win);
    if (found !== null) {
      held = found;
      notify();
    }
  };
  win.addEventListener('hashchange', onHashChange);
  return {
    current: () => held,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    clear() {
      if (held !== null) {
        held = null;
        notify();
      }
    },
    dispose() {
      win.removeEventListener('hashchange', onHashChange);
      listeners.clear();
    },
  };
}

/** A capture that never holds a link (when the app is rendered without one). */
export const NO_LINKS: LinkCapture = {
  current: () => null,
  subscribe: () => () => undefined,
  clear: () => undefined,
  dispose: () => undefined,
};
