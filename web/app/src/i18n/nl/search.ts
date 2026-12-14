/** Nederlandse teksten: search. Same keys and placeholders as `../en/search.ts`. */
import type { Translation } from '../types.ts';
import type { search as en } from '../en/search.ts';

export const search = {} as const satisfies Translation<typeof en>;
