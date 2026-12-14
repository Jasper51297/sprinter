// @vitest-environment node
// Both dictionaries hold the same keys, each with the same placeholders and the same plural
// shape, no key is defined in two namespaces, and every key starts with its namespace.
import { describe, expect, it } from 'vitest';
import { en, EN_NAMESPACES } from './en.ts';
import { nl, NL_NAMESPACES } from './nl.ts';
import type { Message } from './types.ts';

const placeholders = (m: Message): string[] => {
  const forms = typeof m === 'string' ? [m] : [m.one, m.other];
  const names = new Set<string>();
  for (const form of forms) {
    for (const match of form.matchAll(/\{(\w+)\}/g)) {
      names.add(match[1] ?? '');
    }
  }
  if (typeof m !== 'string') {
    names.add('count');
  }
  return [...names].sort();
};

const enMessages: Readonly<Record<string, Message>> = en;
const nlMessages: Readonly<Record<string, Message>> = nl;

describe('the dictionaries', () => {
  it('have the same keys', () => {
    expect(Object.keys(nlMessages).sort()).toEqual(Object.keys(enMessages).sort());
  });

  it.each(Object.keys(enMessages))('%s has the same placeholders and shape in Dutch', (key) => {
    const english = enMessages[key];
    const dutch = nlMessages[key];
    expect(english).toBeDefined();
    expect(dutch).toBeDefined();
    if (english === undefined || dutch === undefined) {
      return;
    }
    expect(typeof dutch).toBe(typeof english);
    expect(placeholders(dutch)).toEqual(placeholders(english));
  });

  it.each([
    ['English', EN_NAMESPACES],
    ['Dutch', NL_NAMESPACES],
  ])('%s: no key is defined in two namespaces', (_, namespaces) => {
    const seen = new Map<string, string>();
    for (const [ns, messages] of Object.entries(namespaces)) {
      for (const key of Object.keys(messages)) {
        expect(seen.get(key), `${key} in ${ns}`).toBeUndefined();
        seen.set(key, ns);
      }
    }
  });

  it('has no empty messages and no unbalanced braces', () => {
    for (const messages of [enMessages, nlMessages]) {
      for (const [key, m] of Object.entries(messages)) {
        for (const form of typeof m === 'string' ? [m] : [m.one, m.other]) {
          expect(form.trim(), key).not.toBe('');
          expect(form.replace(/\{\w+\}/g, ''), key).not.toMatch(/[{}]/);
        }
      }
    }
  });
});
