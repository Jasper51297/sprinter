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
      { name: 'account' },
      { name: 'admin' },
      { name: 'privacy' },
      { name: 'signup', invite: null },
      { name: 'signup', invite: 'I'.repeat(43) },
      { name: 'recover', token: null },
      { name: 'recover', token: 'R'.repeat(43) },
    ];
    for (const r of routes) {
      expect(parseRoute(href(r))).toEqual(r);
    }
  });

  it('reads link tokens only in their shape', () => {
    expect(parseRoute(`#/invite/${'a'.repeat(43)}`)).toEqual({
      name: 'signup',
      invite: 'a'.repeat(43),
    });
    expect(parseRoute('#/invite/short')).toEqual({ name: 'signup', invite: null });
    expect(parseRoute(`#/recover/${'a'.repeat(20)}%3Cscript`)).toEqual({
      name: 'recover',
      token: null,
    });
  });

  it('falls back safely on junk', () => {
    expect(parseRoute('#/bet/abc')).toEqual({ name: 'results' });
    expect(parseRoute('#/whatever')).toEqual({ name: 'search' });
    expect(parseRoute('')).toEqual({ name: 'search' });
  });
});
