/**
 * The languages in React: `useLocale()` re-renders a component when the language changes (the
 * app's root uses it, so the whole app is drawn again), and `<Trans>` draws a message whose
 * placeholders are elements (a link, a bold name) instead of plain text.
 */
import { Fragment, useSyncExternalStore, type ReactNode } from 'react';
import {
  getLanguageChoice,
  getLocale,
  messageParts,
  paramText,
  subscribeLocale,
  type Key,
  type LanguageChoice,
  type Locale,
} from './index.ts';
import type { Dictionary } from './en.ts';
import type { ParamNames } from './types.ts';

/** The active language; the component re-renders when it changes. */
export function useLocale(): Locale {
  return useSyncExternalStore(subscribeLocale, getLocale, getLocale);
}

/** The choice in Settings ('auto' follows the device). */
export function useLanguageChoice(): LanguageChoice {
  return useSyncExternalStore(subscribeLocale, getLanguageChoice, getLanguageChoice);
}

/** Elements (or text, or numbers) for each placeholder of message `K`. */
export type RichParams<K extends Key> = {
  readonly [P in ParamNames<Dictionary[K]>]: P extends 'count' ? number : ReactNode;
};

type TransProps<K extends Key> = { readonly k: K } & ([ParamNames<Dictionary[K]>] extends [never]
  ? { readonly params?: undefined }
  : { readonly params: RichParams<K> });

/** Message `k` with elements in its placeholders: `<Trans k="app.signedInAs" params={{ username: <strong>{name}</strong> }} />`. */
export function Trans<K extends Key>(props: TransProps<K>) {
  useLocale();
  const params: Readonly<Record<string, unknown>> = props.params ?? {};
  return (
    <>
      {messageParts(props.k, params).map((part, i) =>
        'text' in part ? (
          <Fragment key={i}>{part.text}</Fragment>
        ) : (
          <Fragment key={i}>{placeholder(params[part.name])}</Fragment>
        ),
      )}
    </>
  );
}

function placeholder(value: unknown): ReactNode {
  if (typeof value === 'number') {
    return paramText(value);
  }
  return value as ReactNode;
}
