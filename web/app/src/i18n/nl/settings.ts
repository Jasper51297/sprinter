/** Nederlandse teksten: settings. Same keys and placeholders as `../en/settings.ts`. */
import type { Translation } from '../types.ts';
import type { settings as en } from '../en/settings.ts';

export const settings = {} as const satisfies Translation<typeof en>;
