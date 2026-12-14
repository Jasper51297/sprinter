/** Nederlandse teksten: auth. Same keys and placeholders as `../en/auth.ts`. */
import type { Translation } from '../types.ts';
import type { auth as en } from '../en/auth.ts';

export const auth = {} as const satisfies Translation<typeof en>;
