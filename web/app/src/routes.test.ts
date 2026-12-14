import { describe, expect, it } from 'vitest';
import { href, linkUrl, parseRoute, type Route } from './routes.ts';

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
      { name: 'signup' },
      { name: 'recover' },
    ];
    for (const r of routes) {
      expect(parseRoute(href(r))).toEqual(r);
    }
  });

  it('never carries a link token: links are read by link.ts', () => {
    expect(parseRoute(`#/invite/${'a'.repeat(43)}`)).toEqual({ name: 'signup' });
    expect(parseRoute(`#/recover/${'a'.repeat(43)}`)).toEqual({ name: 'recover' });
  });

  it("builds link addresses only from tokens of the server's shape", () => {
    expect(linkUrl('invite', 'I'.repeat(43))).toBe(
      `${window.location.origin}/#/invite/${'I'.repeat(43)}`,
    );
    expect(() => linkUrl('recovery', 'short')).toThrow();
    expect(() => linkUrl('recovery', `${'R'.repeat(43)}/x`)).toThrow();
  });

  it('falls back safely on junk', () => {
    expect(parseRoute('#/bet/abc')).toEqual({ name: 'results' });
    expect(parseRoute('#/whatever')).toEqual({ name: 'search' });
    expect(parseRoute('')).toEqual({ name: 'search' });
  });
});
