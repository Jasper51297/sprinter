// @vitest-environment node
// Recent stations: newest first, at most 8, without repeats, and only for their own account.
import { describe, expect, it } from 'vitest';
import { MAX_RECENT, recentsOf, withSearch } from './recents.ts';

describe('recent stations', () => {
  it('puts a search in front, without repeats, keeping at most 8', () => {
    expect(withSearch([], 'a', 'b')).toEqual(['a', 'b']);
    expect(withSearch(['a', 'b', 'c'], 'c', 'a')).toEqual(['c', 'a', 'b']);
    const many = ['1', '2', '3', '4', '5', '6', '7', '8'];
    expect(withSearch(many, 'x', 'y')).toEqual(['x', 'y', '1', '2', '3', '4', '5', '6']);
    expect(withSearch(many, 'x', 'y')).toHaveLength(MAX_RECENT);
  });

  it('are read only for the account they belong to', () => {
    const stored = { accountId: 'acct1', ids: ['a', 'b', 7] };
    expect(recentsOf(stored, 'acct1')).toEqual(['a', 'b']);
    expect(recentsOf(stored, 'acct2')).toEqual([]);
    expect(recentsOf(stored, null)).toEqual([]);
    expect(recentsOf('junk', 'acct1')).toEqual([]);
  });
});
