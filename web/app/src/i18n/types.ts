/**
 * Types of the app's dictionaries (`en.ts`, `nl.ts`).
 *
 * A message is a string with named placeholders (`'Saves {time} if you make it'`), or a plural:
 * one string per plural form, chosen for the `count` parameter with `Intl.PluralRules` (Dutch and
 * English have the forms `one` and `other`). The placeholders are part of the message's type, so
 * `t()` refuses a call with a missing or unknown parameter, and the Dutch dictionary must use the
 * same placeholders as the English one (checked in `nl.ts`).
 */

/** A message with a form per plural category, chosen by the `count` parameter. */
export interface Plural {
  readonly one: string;
  readonly other: string;
}

export type Message = string | Plural;

/** The names of the `{placeholders}` in a template string. */
type Placeholders<S extends string> = S extends `${string}{${infer P}}${infer Rest}`
  ? P | Placeholders<Rest>
  : never;

/** The parameters a message takes: its placeholders, and `count` for a plural. */
export type ParamNames<M> = M extends Plural
  ? Placeholders<M['one']> | Placeholders<M['other']> | 'count'
  : M extends string
    ? Placeholders<M>
    : never;

/** What a translation of dictionary `D` must be: the same keys, a plural where `D` has one. */
export type Translation<D> = { readonly [K in keyof D]: D[K] extends Plural ? Plural : string };

/** True when two unions hold the same members. */
export type SameMembers<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;

/**
 * The keys whose message (or a plural form of it) is typed `string` instead of its literal text,
 * as `'a' + 'b'` is: its placeholders would escape every check. Each message must be one
 * string literal.
 */
export type WidenedKeys<D> = {
  [K in keyof D]: D[K] extends Plural
    ? string extends D[K]['one'] | D[K]['other']
      ? K
      : never
    : string extends D[K]
      ? K
      : never;
}[keyof D];
