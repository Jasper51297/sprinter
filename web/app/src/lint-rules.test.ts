// @vitest-environment node
// The lint rules that guard privacy and safety hold however the code is written: the phone's
// position is asked for only in domain/location.ts (decision D26), and nothing writes raw HTML.
import { fileURLToPath } from 'node:url';
import { ESLint } from 'eslint';
import { beforeAll, describe, expect, it } from 'vitest';

const WEB = fileURLToPath(new URL('../..', import.meta.url));
const eslint = new ESLint({ cwd: WEB });

// Loading the configuration (typescript-eslint) takes seconds the first time.
beforeAll(async () => {
  await eslint.lintText('', { filePath: `${WEB}app/src/warm-up.ts` });
}, 60_000);

async function messages(code: string, file: string): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: `${WEB}app/src/${file}` });
  return (result?.messages ?? []).map((m) => m.message);
}

describe('the position', () => {
  it.each([
    'navigator.geolocation.getCurrentPosition(() => undefined);',
    'window.navigator.geolocation.getCurrentPosition(() => undefined);',
    "globalThis.navigator['geolocation'].watchPosition(() => undefined);",
  ])('is refused outside domain/location.ts: %s', async (code) => {
    expect(await messages(`export const x = () => ${code}`, 'screens/Anywhere.ts')).toContain(
      'the position is used only in app/src/domain/location.ts, on the phone (decision D26)',
    );
  });

  it('is allowed in domain/location.ts, where raw HTML is still refused', async () => {
    const found = await messages(
      'export const x = () => navigator.geolocation; export const y = (e: HTMLElement) => { e.innerHTML = ""; };',
      'domain/location.ts',
    );
    expect(found).toEqual(['never write raw HTML into the DOM']);
  });
});
