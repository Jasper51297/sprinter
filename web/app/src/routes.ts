/**
 * Hash routes (#/results, #/bet/0/transfer/1, ...). Hash routing needs no server rules and
 * works offline from the service worker's cached index.html. The phone's back button works.
 *
 * Invite and recovery links carry their token in the fragment (`#/invite/<token>`,
 * `#/recover/<token>`), which browsers never send to a server. The screen that receives one
 * keeps it in memory and replaces the address with the route without the token
 * (`forgetLinkToken`), so it does not stay in the address bar or the history.
 */
import { useSyncExternalStore } from 'react';

export type Group = 'bet' | 'base';

export type Route =
  | { readonly name: 'search' }
  | { readonly name: 'results' }
  | { readonly name: 'itinerary'; readonly group: Group; readonly index: number }
  | {
      readonly name: 'transfer' | 'live';
      readonly group: Group;
      readonly index: number;
      readonly leg: number;
    }
  | { readonly name: 'history' }
  | { readonly name: 'profiles' }
  | { readonly name: 'settings' }
  | { readonly name: 'account' }
  | { readonly name: 'admin' }
  | { readonly name: 'privacy' }
  /** Sign-up; `invite` is the token of an invite link. */
  | { readonly name: 'signup'; readonly invite: string | null }
  /** Recovery; `token` is the token of a recovery link. */
  | { readonly name: 'recover'; readonly token: string | null };

/** The shape of an invite or recovery link token (the server's pattern). */
const LINK_TOKEN = /^[A-Za-z0-9_-]{32,64}$/;

const linkToken = (s: string | undefined): string | null =>
  s !== undefined && LINK_TOKEN.test(s) ? s : null;

const index = (s: string | undefined): number | null =>
  s !== undefined && /^\d{1,3}$/.test(s) ? Number(s) : null;

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, '').split('/').filter(Boolean);
  const [head, a, sub, b] = parts;
  switch (head) {
    case 'results':
    case 'history':
    case 'profiles':
    case 'settings':
    case 'account':
    case 'admin':
    case 'privacy':
      return { name: head };
    case 'signup':
      return { name: 'signup', invite: null };
    case 'invite':
      return { name: 'signup', invite: linkToken(a) };
    case 'recover':
      return { name: 'recover', token: linkToken(a) };
    case 'bet':
    case 'base': {
      const i = index(a);
      if (i === null) {
        return { name: 'results' };
      }
      const leg = index(b);
      if ((sub === 'transfer' || sub === 'live') && leg !== null) {
        return { name: sub, group: head, index: i, leg };
      }
      return { name: 'itinerary', group: head, index: i };
    }
    default:
      return { name: 'search' };
  }
}

export function href(route: Route): string {
  switch (route.name) {
    case 'search':
      return '#/';
    case 'itinerary':
      return `#/${route.group}/${route.index}`;
    case 'transfer':
    case 'live':
      return `#/${route.group}/${route.index}/${route.name}/${route.leg}`;
    case 'signup':
      return route.invite === null ? '#/signup' : `#/invite/${route.invite}`;
    case 'recover':
      return route.token === null ? '#/recover' : `#/recover/${route.token}`;
    default:
      return `#/${route.name}`;
  }
}

export function navigate(route: Route): void {
  window.location.hash = href(route);
}

/**
 * Replace the address with `route` without adding a history entry or firing `hashchange`:
 * used to drop a link token from the address once it has been read.
 */
export function forgetLinkToken(route: Route): void {
  window.history.replaceState(window.history.state, '', href(route));
}

/** The full address of an invite or recovery link, for the admin to send. */
export function linkUrl(kind: 'invite' | 'recovery', token: string): string {
  const path = kind === 'invite' ? `#/invite/${token}` : `#/recover/${token}`;
  return `${window.location.origin}/${path}`;
}

const subscribe = (onChange: () => void): (() => void) => {
  window.addEventListener('hashchange', onChange);
  return () => window.removeEventListener('hashchange', onChange);
};

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return parseRoute(hash);
}
