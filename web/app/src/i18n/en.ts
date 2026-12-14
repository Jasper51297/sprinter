/**
 * The English dictionary: every text the app shows, by key. Keys start with their namespace
 * (`search.`, `results.`, …); each namespace lives in `en/<namespace>.ts`. English is the
 * reference: `nl.ts` must have the same keys and placeholders.
 */
import type { WidenedKeys } from './types.ts';
import { account } from './en/account.ts';
import { admin } from './en/admin.ts';
import { auth } from './en/auth.ts';
import { common } from './en/common.ts';
import { explain } from './en/explain.ts';
import { favourites } from './en/favourites.ts';
import { history } from './en/history.ts';
import { intro } from './en/intro.ts';
import { live } from './en/live.ts';
import { privacy } from './en/privacy.ts';
import { profiles } from './en/profiles.ts';
import { results } from './en/results.ts';
import { search } from './en/search.ts';
import { settings } from './en/settings.ts';

/** The namespaces one by one (a test checks that no key is defined twice). */
export const EN_NAMESPACES = {
  common,
  search,
  results,
  live,
  auth,
  privacy,
  account,
  admin,
  history,
  profiles,
  settings,
  explain,
  intro,
  favourites,
} as const;

export const en = {
  ...common,
  ...search,
  ...results,
  ...live,
  ...auth,
  ...privacy,
  ...account,
  ...admin,
  ...history,
  ...profiles,
  ...settings,
  ...explain,
  ...intro,
  ...favourites,
} as const;

export type Dictionary = typeof en;

/** Does not compile, and names the keys, when a message is not one string literal. */
export const LITERAL_MESSAGES: [WidenedKeys<Dictionary>] extends [never]
  ? true
  : { widened: WidenedKeys<Dictionary> } = true;
