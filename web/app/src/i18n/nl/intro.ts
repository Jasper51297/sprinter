/** Nederlandse teksten: intro. Same keys and placeholders as `../en/intro.ts`. */
import type { Translation } from '../types.ts';
import type { intro as en } from '../en/intro.ts';

export const intro = {} as const satisfies Translation<typeof en>;
