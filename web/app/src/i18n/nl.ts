/**
 * The Dutch dictionary: the same keys as `en.ts`, each with the same placeholders (checked below
 * by the compiler, and again by `dictionaries.test.ts`). Each namespace lives in
 * `nl/<namespace>.ts`.
 */
import type { Dictionary } from './en.ts';
import type { ParamNames, SameMembers, Translation, WidenedKeys } from './types.ts';
import { account } from './nl/account.ts';
import { admin } from './nl/admin.ts';
import { auth } from './nl/auth.ts';
import { common } from './nl/common.ts';
import { explain } from './nl/explain.ts';
import { favourites } from './nl/favourites.ts';
import { history } from './nl/history.ts';
import { intro } from './nl/intro.ts';
import { live } from './nl/live.ts';
import { privacy } from './nl/privacy.ts';
import { profiles } from './nl/profiles.ts';
import { results } from './nl/results.ts';
import { search } from './nl/search.ts';
import { settings } from './nl/settings.ts';

/** The namespaces one by one (a test checks that no key is defined twice). */
export const NL_NAMESPACES = {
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

export const nl = {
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
} as const satisfies Translation<Dictionary>;

/** The keys whose Dutch message has other placeholders than the English one. */
type Mismatched = {
  [K in keyof Dictionary]: SameMembers<
    ParamNames<Dictionary[K]>,
    ParamNames<(typeof nl)[K]>
  > extends true
    ? never
    : K;
}[keyof Dictionary];

/** Does not compile, and names the keys, when a Dutch message's placeholders differ. */
export const PLACEHOLDERS_MATCH: [Mismatched] extends [never] ? true : { mismatched: Mismatched } =
  true;

/** Does not compile, and names the keys, when a Dutch message is not one string literal. */
export const LITERAL_MESSAGES: [WidenedKeys<typeof nl>] extends [never]
  ? true
  : { widened: WidenedKeys<typeof nl> } = true;
