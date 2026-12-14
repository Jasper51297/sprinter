/** Nederlandse teksten: explain. Same keys and placeholders as `../en/explain.ts`. */
import type { Translation } from '../types.ts';
import type { explain as en } from '../en/explain.ts';

export const explain = {} as const satisfies Translation<typeof en>;
