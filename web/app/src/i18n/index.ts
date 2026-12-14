/**
 * The app's languages: Dutch and English.
 *
 * - `t(key, params)` returns a text in the active language. Placeholders (`{name}`) are filled
 *   from `params`; numbers are formatted for the language ("20.000" in Dutch, "20,000" in
 *   English, grouping from five digits). A plural message picks its form for `params.count`
 *   with `Intl.PluralRules`.
 * - The active language is the device's (`navigator.languages`: the first Dutch or English
 *   entry decides, `nl*` gives Dutch, anything else English) unless Settings chose one. That
 *   choice is kept on the phone (IndexedDB key `language`) and read before the first screen is
 *   drawn (`loadLanguage`). `<html lang>` follows the active language.
 * - A change applies at once: the app's root re-renders whenever the language changes
 *   (`useLocale` in `react.tsx`), so every text is drawn again without a reload. Texts are
 *   therefore never kept in state or memos; keep the key or the data and call `t` when drawing.
 * - Dates, times, durations and numbers use `Intl` with the language's locale (`nl-NL`,
 *   `en-GB`); times are always Amsterdam time (`domain/time.ts`).
 */
import type { Store } from '../storage/db.ts';
import { en, type Dictionary } from './en.ts';
import { nl } from './nl.ts';
import type { Message, ParamNames, Plural, Translation } from './types.ts';

export type Locale = 'nl' | 'en';
/** What Settings offers: follow the device, or one language. */
export type LanguageChoice = 'auto' | Locale;
export type Key = keyof Dictionary;

/** The parameters of message `K`: `count` is a number, any other placeholder a string or number. */
export type Params<K extends Key> = {
  readonly [P in ParamNames<Dictionary[K]>]: P extends 'count' ? number : string | number;
};

/** `t(key)` for a message without placeholders, `t(key, params)` for one with. */
export type Args<K extends Key> = [ParamNames<Dictionary[K]>] extends [never]
  ? []
  : [params: Params<K>];

export const LANGUAGE_CHOICES: readonly LanguageChoice[] = ['auto', 'nl', 'en'];

const DICTIONARIES: Readonly<Record<Locale, Translation<Dictionary>>> = { en, nl };

/** The BCP 47 tag `Intl` formats with: Dutch as in the Netherlands, English as in Britain. */
const TAGS: Readonly<Record<Locale, string>> = { nl: 'nl-NL', en: 'en-GB' };

/** The language for a list of preferred languages: the first Dutch or English one, else English. */
export function detectLocale(languages: readonly string[]): Locale {
  for (const language of languages) {
    const tag = language.toLowerCase();
    if (tag === 'nl' || tag.startsWith('nl-')) {
      return 'nl';
    }
    if (tag === 'en' || tag.startsWith('en-')) {
      return 'en';
    }
  }
  return 'en';
}

function deviceLanguages(): readonly string[] {
  if (typeof navigator === 'undefined') {
    return [];
  }
  const list = Array.isArray(navigator.languages) ? navigator.languages : [];
  return list.length > 0 ? list : [navigator.language ?? ''];
}

/** A stored choice, or 'auto' for anything else. */
export function parseLanguageChoice(value: unknown): LanguageChoice {
  return value === 'nl' || value === 'en' ? value : 'auto';
}

let choice: LanguageChoice = 'auto';
let detected: Locale = detectLocale(deviceLanguages());
let active: Locale = detected;
const listeners = new Set<() => void>();

function apply(): void {
  const next = choice === 'auto' ? detected : choice;
  if (typeof document !== 'undefined') {
    document.documentElement.lang = next;
  }
  if (next !== active) {
    active = next;
    listeners.forEach((listener) => listener());
  }
}

/** The active language. */
export function getLocale(): Locale {
  return active;
}

/** What Settings chose ('auto': the device's language). */
export function getLanguageChoice(): LanguageChoice {
  return choice;
}

/** The language the device asks for (what 'auto' gives). */
export function deviceLocale(): Locale {
  return detected;
}

/** Calls `listener` whenever the active language or the choice changes. */
export function subscribeLocale(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Use this language (or the device's, for 'auto') from now on. */
export function setLanguageChoice(next: LanguageChoice): void {
  const changed = next !== choice;
  choice = next;
  const before = active;
  apply();
  if (changed && before === active) {
    listeners.forEach((listener) => listener()); // Settings shows the choice itself
  }
}

/** Reads the choice kept on the phone and applies it (before the first screen is drawn). */
export async function loadLanguage(store: Pick<Store, 'get'>): Promise<void> {
  let stored: unknown = null;
  try {
    stored = await store.get('language');
  } catch {
    // Storage that cannot be read leaves the device's language.
  }
  setLanguageChoice(parseLanguageChoice(stored));
}

/** Applies the choice at once and keeps it on the phone. Throws when storage fails. */
export async function saveLanguage(store: Pick<Store, 'set'>, next: LanguageChoice): Promise<void> {
  setLanguageChoice(next);
  await store.set('language', next);
}

/** Tests: back to the device's language, as at start. */
export function resetLanguage(): void {
  detected = detectLocale(deviceLanguages());
  setLanguageChoice('auto');
}

if (typeof window !== 'undefined') {
  // The device's language changed while the app is open.
  window.addEventListener('languagechange', () => {
    detected = detectLocale(deviceLanguages());
    apply();
  });
}

/** The `Intl` locale tag of the active language ('nl-NL' or 'en-GB'). */
export function localeTag(locale: Locale = active): string {
  return TAGS[locale];
}

const numberFormats = new Map<string, Intl.NumberFormat>();
const pluralRules = new Map<Locale, Intl.PluralRules>();

/** A number for people in the active language: '3,2' and '20.000' in Dutch. */
export function formatNumber(n: number, maximumFractionDigits = 2): string {
  const id = `${active}|${maximumFractionDigits}`;
  let format = numberFormats.get(id);
  if (format === undefined) {
    format = new Intl.NumberFormat(TAGS[active], {
      maximumFractionDigits,
      useGrouping: 'min2',
    });
    numberFormats.set(id, format);
  }
  return format.format(n);
}

/** A number with exactly `digits` decimals in the active language: '3,0' and '3.0'. */
export function formatFixed(n: number, digits: number): string {
  const id = `${active}|fixed${digits}`;
  let format = numberFormats.get(id);
  if (format === undefined) {
    format = new Intl.NumberFormat(TAGS[active], {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
      useGrouping: 'min2',
    });
    numberFormats.set(id, format);
  }
  return format.format(n);
}

function pluralForm(message: Plural, count: number): string {
  let rules = pluralRules.get(active);
  if (rules === undefined) {
    rules = new Intl.PluralRules(TAGS[active]);
    pluralRules.set(active, rules);
  }
  return rules.select(count) === 'one' ? message.one : message.other;
}

/** The template of a message in the active language, its plural form chosen for `count`. */
function template(key: Key, params: Readonly<Record<string, unknown>>): string {
  const message = DICTIONARIES[active][key] as Message | undefined;
  if (message === undefined) {
    return key; // a key no dictionary has (never by type; tolerated at run time)
  }
  if (typeof message === 'string') {
    return message;
  }
  const count = params['count'];
  return pluralForm(message, typeof count === 'number' ? count : 0);
}

const PLACEHOLDER = /\{(\w+)\}/g;

/** A placeholder's value as text: numbers formatted for the language, strings as they are. */
export function paramText(value: unknown): string {
  return typeof value === 'number' ? formatNumber(value) : String(value);
}

/** The text of message `key` in the active language, with its placeholders filled in. */
export function t<K extends Key>(key: K, ...args: Args<K>): string {
  const params: Readonly<Record<string, unknown>> = args[0] ?? {};
  return template(key, params).replace(PLACEHOLDER, (whole, name: string) =>
    name in params ? paramText(params[name]) : whole,
  );
}

/** A piece of a message: literal text, or the name of a placeholder. */
export type MessagePart = { readonly text: string } | { readonly name: string };

/**
 * The pieces of message `key`: literal text, and the names of its placeholders in between
 * (for `Trans`, which puts elements in those places).
 */
export function messageParts(
  key: Key,
  params: Readonly<Record<string, unknown>>,
): readonly MessagePart[] {
  const parts: MessagePart[] = [];
  const source = template(key, params);
  let last = 0;
  for (const match of source.matchAll(PLACEHOLDER)) {
    const index = match.index;
    if (index > last) {
      parts.push({ text: source.slice(last, index) });
    }
    parts.push({ name: match[1] ?? '' });
    last = index + match[0].length;
  }
  if (last < source.length) {
    parts.push({ text: source.slice(last) });
  }
  return parts;
}

/** True when `key` is a message key (for texts chosen by a code from the server). */
export function isKey(key: string): key is Key {
  return Object.prototype.hasOwnProperty.call(en, key);
}
