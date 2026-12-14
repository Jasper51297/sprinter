// The language core: detection from the device, the choice in Settings kept on the phone, plural
// forms, numbers and dates for the language, <html lang>, and failure messages that follow a
// change of language.
import { describe, expect, it } from 'vitest';
import { ApiFailure, failureOf, failureText } from '../engine/http.ts';
import {
  formatAge,
  formatDateTime,
  formatDay,
  formatDuration,
  formatServiceDate,
} from '../domain/time.ts';
import { freshStore } from '../test/fixtures.ts';
import {
  detectLocale,
  formatNumber,
  getLanguageChoice,
  getLocale,
  loadLanguage,
  messageParts,
  parseLanguageChoice,
  saveLanguage,
  setLanguageChoice,
  subscribeLocale,
  t,
} from './index.ts';

const EPOCH = Date.UTC(2026, 11, 14, 7, 5) / 1000; // Mon 14 Dec 2026 08:05 in Amsterdam

describe('detecting the language', () => {
  it.each([
    [['nl-NL'], 'nl'],
    [['nl'], 'nl'],
    [['nl-BE', 'en'], 'nl'],
    [['en-US', 'nl-NL'], 'en'],
    [['de-DE', 'nl-NL'], 'nl'],
    [['de-DE', 'fr'], 'en'],
    [['NL-nl'], 'nl'],
    [['nld'], 'en'],
    [[], 'en'],
  ] as const)('%j gives %s', (languages, locale) => {
    expect(detectLocale(languages)).toBe(locale);
  });

  it('follows the device (English in the test browser) until Settings chooses', () => {
    expect(getLanguageChoice()).toBe('auto');
    expect(getLocale()).toBe('en');
    expect(document.documentElement.lang).toBe('en');
  });
});

describe('the choice in Settings', () => {
  it('applies at once, sets <html lang> and tells listeners', () => {
    let calls = 0;
    const stop = subscribeLocale(() => (calls += 1));
    setLanguageChoice('nl');
    expect(getLocale()).toBe('nl');
    expect(document.documentElement.lang).toBe('nl');
    expect(t('nav.search')).toBe('Zoeken');
    setLanguageChoice('auto');
    expect(getLocale()).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    stop();
    expect(calls).toBe(2);
  });

  it('is kept on the phone and read back at start', async () => {
    const store = await freshStore();
    await saveLanguage(store, 'nl');
    expect(await store.get('language')).toBe('nl');
    setLanguageChoice('auto');
    await loadLanguage(store);
    expect(getLanguageChoice()).toBe('nl');
    expect(getLocale()).toBe('nl');
  });

  it('treats anything else stored as automatic', async () => {
    expect(parseLanguageChoice('de')).toBe('auto');
    expect(parseLanguageChoice(null)).toBe('auto');
    expect(parseLanguageChoice('en')).toBe('en');
    const failing = { get: () => Promise.reject(new Error('no storage')) };
    setLanguageChoice('nl');
    await loadLanguage(failing);
    expect(getLanguageChoice()).toBe('auto');
  });
});

describe('messages', () => {
  it('fill placeholders and pick plural forms per language', () => {
    expect(t('time.daysOld', { count: 1 })).toBe('1 day old');
    expect(t('time.daysOld', { count: 3 })).toBe('3 days old');
    setLanguageChoice('nl');
    expect(t('time.daysOld', { count: 1 })).toBe('1 dag oud');
    expect(t('time.daysOld', { count: 3 })).toBe('3 dagen oud');
    expect(t('app.signedInAs', { username: 'jasper' })).toBe('Ingelogd als jasper');
  });

  it('format numbers for the language, grouping from five digits', () => {
    expect(formatNumber(3.2)).toBe('3.2');
    expect(formatNumber(20000)).toBe('20,000');
    expect(formatNumber(2026)).toBe('2026');
    setLanguageChoice('nl');
    expect(formatNumber(3.2)).toBe('3,2');
    expect(formatNumber(20000)).toBe('20.000');
    expect(t('error.logFull', { max: 20000 })).toBe(
      'Het logboek met uitkomsten op je server is vol (20.000 uitkomsten).',
    );
  });

  it('split into text and placeholders for elements', () => {
    expect(messageParts('app.signedInAs', {})).toEqual([
      { text: 'Signed in as ' },
      { name: 'username' },
    ]);
  });
});

describe('dates and durations', () => {
  it('are written in the language, in Amsterdam time', () => {
    expect(formatDateTime(EPOCH)).toBe('14 Dec 08:05');
    expect(formatDay(EPOCH)).toBe('14 Dec 2026');
    expect(formatServiceDate('20261214')).toBe('Mon 14 Dec');
    expect(formatDuration(3900)).toBe('1 h 05 min');
    expect(formatAge(3 * 86400)).toBe('3 days old');
    setLanguageChoice('nl');
    expect(formatDateTime(EPOCH)).toBe('14 dec 08:05');
    expect(formatDay(EPOCH)).toBe('14 dec 2026');
    expect(formatServiceDate('20261214')).toBe('ma 14 dec');
    expect(formatDuration(3900)).toBe('1 u 05 min');
    expect(formatDuration(45)).toBe('45 s');
    expect(formatAge(30)).toBe('zojuist');
    expect(formatAge(3 * 86400)).toBe('3 dagen oud');
  });
});

describe('failure messages', () => {
  it('are written in the language active when they are read', async () => {
    const failure = await failureOf(
      new Response(JSON.stringify({ detail: 'x', code: 'rate-limited' }), {
        status: 429,
        headers: { 'Retry-After': '12' },
      }),
    );
    expect(failureText(failure)).toBe('Too many requests: try again in 12 s.');
    setLanguageChoice('nl');
    expect(failureText(failure)).toBe('Te veel verzoeken: probeer het over 12 s opnieuw.');
    expect(failureText(new Error('x'))).toBe('Er ging iets mis in de app. Probeer het opnieuw.');
    expect(new ApiFailure('server', 'fixed').message).toBe('fixed');
  });
});
