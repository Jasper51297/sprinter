/** Nederlandse teksten: live. Same keys and placeholders as `../en/live.ts`. */
import type { Translation } from '../types.ts';
import type { live as en } from '../en/live.ts';

export const live = {} as const satisfies Translation<typeof en>;
