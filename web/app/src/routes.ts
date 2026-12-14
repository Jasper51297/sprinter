/**
 * Hash routes (#/results, #/bet/0/transfer/1, ...). Hash routing needs no server rules and
 * works offline from the service worker's cached index.html. The phone's back button works.
 *
 * Invite and recovery links (`#/invite/<token>`, `#/recover/<token>`) are read and replaced by
 * their route before anything else runs (`link.ts`); routes never carry a token.
 */
import { useSyncExternalStore } from 'react';
import { LINK_TOKEN } from './link.ts';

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
  | { readonly name: 'favourites' }
  | { readonly name: 'signup' }
  | { readonly name: 'recover' };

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
    case 'favourites':
    case 'signup':
    case 'recover':
      return { name: head };
    case 'invite':
      return { name: 'signup' };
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
    default:
      return `#/${route.name}`;
  }
}

export function navigate(route: Route): void {
  window.location.hash = href(route);
}

/** Show `route` instead of the current one, without a new history entry. */
export function replaceRoute(route: Route): void {
  window.history.replaceState(window.history.state, '', href(route));
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}

/** The full address of an invite or recovery link, for the admin to send. Throws for a token
 * without the server's shape. */
export function linkUrl(kind: 'invite' | 'recovery', token: string): string {
  if (!LINK_TOKEN.test(token)) {
    throw new Error('not a link token');
  }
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
