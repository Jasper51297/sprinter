/** Nederlandse teksten: history. Same keys and placeholders as `../en/history.ts`. */
import type { Translation } from '../types.ts';
import type { history as en } from '../en/history.ts';

export const history = {} as const satisfies Translation<typeof en>;
