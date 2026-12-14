/** Nederlandse teksten: profiles. Same keys and placeholders as `../en/profiles.ts`. */
import type { Translation } from '../types.ts';
import type { profiles as en } from '../en/profiles.ts';

export const profiles = {} as const satisfies Translation<typeof en>;
