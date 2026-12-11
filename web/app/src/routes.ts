/**
 * Hash routes (#/results, #/bet/0/transfer/1, ...). Hash routing needs no server rules and
 * works offline from the service worker's cached index.html. The phone's back button works.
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
  | { readonly name: 'settings' };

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
      return { name: head };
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

const subscribe = (onChange: () => void): (() => void) => {
  window.addEventListener('hashchange', onChange);
  return () => window.removeEventListener('hashchange', onChange);
};

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  return parseRoute(hash);
}
