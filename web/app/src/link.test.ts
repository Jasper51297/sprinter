import { afterEach, describe, expect, it, vi } from 'vitest';
import { captureLinks, takeLinkToken } from './link.ts';

const TOKEN = 'T'.repeat(43);

afterEach(() => {
  vi.restoreAllMocks();
  window.location.hash = '';
});

describe('takeLinkToken', () => {
  it('reads the token and replaces the history entry (never pushes one)', () => {
    window.location.hash = `#/recover/${TOKEN}`;
    const length = window.history.length;
    const push = vi.spyOn(window.history, 'pushState');
    const replace = vi.spyOn(window.history, 'replaceState');
    expect(takeLinkToken(window)).toEqual({ kind: 'recovery', token: TOKEN });
    expect(window.location.hash).toBe('#/recover');
    expect(window.history.length).toBe(length);
    expect(replace).toHaveBeenCalledTimes(1);
    expect(push).not.toHaveBeenCalled();
  });

  it('an invite link becomes the sign-up route', () => {
    window.location.hash = `#/invite/${TOKEN}`;
    expect(takeLinkToken(window)).toEqual({ kind: 'invite', token: TOKEN });
    expect(window.location.hash).toBe('#/signup');
  });

  it.each([
    [`${TOKEN}.`, TOKEN],
    [`${TOKEN})`, TOKEN],
    [`${TOKEN}%2E`, TOKEN],
    [`${TOKEN}/anything?else=1`, TOKEN],
  ])('drops what follows the token (%s)', (rest, token) => {
    window.location.hash = `#/recover/${rest}`;
    expect(takeLinkToken(window)).toEqual({ kind: 'recovery', token });
    expect(window.location.hash).toBe('#/recover');
  });

  it.each(['short', `${'x'.repeat(70)}`, '%E0%A4%A', ''])(
    'an incomplete link (%s) has no token but still leaves the address',
    (rest) => {
      window.location.hash = `#/recover/${rest}`;
      expect(takeLinkToken(window)).toEqual({ kind: 'recovery', token: null });
      expect(window.location.hash).toBe('#/recover');
    },
  );

  it('leaves other addresses alone', () => {
    for (const hash of ['#/recover', '#/signup', '#/results', '#/recovery/x', '']) {
      window.location.hash = hash;
      const replace = vi.spyOn(window.history, 'replaceState');
      expect(takeLinkToken(window)).toBeNull();
      expect(replace).not.toHaveBeenCalled();
      replace.mockRestore();
    }
  });
});

describe('captureLinks', () => {
  it('takes a link at once and on every later hash change, and forgets it on clear', async () => {
    window.location.hash = `#/invite/${TOKEN}`;
    const links = captureLinks(window);
    expect(links.current()).toEqual({ kind: 'invite', token: TOKEN });
    const heard = vi.fn();
    links.subscribe(heard);
    links.clear();
    expect(links.current()).toBeNull();

    const changed = new Promise<void>((resolve) =>
      window.addEventListener('hashchange', () => resolve(), { once: true }),
    );
    window.location.hash = `#/recover/${'R'.repeat(43)}`; // a link pasted into the open tab
    await changed;
    expect(links.current()).toEqual({ kind: 'recovery', token: 'R'.repeat(43) });
    expect(window.location.hash).toBe('#/recover');
    expect(heard).toHaveBeenCalledTimes(2);
    links.dispose();
  });
});
