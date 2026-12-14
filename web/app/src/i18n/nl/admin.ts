/** Nederlandse teksten: admin. Same keys and placeholders as `../en/admin.ts`. */
import type { Translation } from '../types.ts';
import type { admin as en } from '../en/admin.ts';

export const admin = {} as const satisfies Translation<typeof en>;
