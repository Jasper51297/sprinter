import { describe, expect, it } from 'vitest';
import { href, parseRoute, type Route } from './routes.ts';

describe('hash routes', () => {
  it('round-trips every route', () => {
    const routes: Route[] = [
      { name: 'search' },
      { name: 'results' },
      { name: 'itinerary', group: 'bet', index: 2 },
      { name: 'transfer', group: 'base', index: 0, leg: 1 },
      { name: 'live', group: 'bet', index: 1, leg: 3 },
      { name: 'history' },
      { name: 'profiles' },
      { name: 'settings' },
    ];
    for (const r of routes) {
      expect(parseRoute(href(r))).toEqual(r);
    }
  });

  it('falls back safely on junk', () => {
    expect(parseRoute('#/bet/abc')).toEqual({ name: 'results' });
    expect(parseRoute('#/whatever')).toEqual({ name: 'search' });
    expect(parseRoute('')).toEqual({ name: 'search' });
  });
});
