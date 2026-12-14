/** Nederlandse teksten: results. Same keys and placeholders as `../en/results.ts`. */
import type { Translation } from '../types.ts';
import type { results as en } from '../en/results.ts';

export const results = {} as const satisfies Translation<typeof en>;
