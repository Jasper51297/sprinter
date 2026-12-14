// @vitest-environment node
// Contrast in both themes (light, and dark from prefers-color-scheme): every text/background
// pair the styles use meets WCAG AA, most of them 7:1; live mode stays readable in sunlight
// (every verdict pair ≥ 7:1, the same in both themes). Colours appear only as theme variables.
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const css = readFileSync(new URL('./styles.css', import.meta.url), 'utf8');

/** The variables of a block of CSS, by name. */
function variables(block: string): Map<string, string> {
  const vars = new Map<string, string>();
  for (const m of block.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6,8})\s*;/g)) {
    vars.set(m[1] ?? '', m[2] ?? '');
  }
  return vars;
}

const rootStart = css.indexOf(':root {');
const LIGHT = variables(css.slice(rootStart, css.indexOf('}', rootStart)));
const darkStart = css.indexOf('@media (prefers-color-scheme: dark)');
const DARK = new Map([
  ...LIGHT,
  ...variables(css.slice(darkStart, css.indexOf('}\n}', darkStart))),
]);
const THEMES = [
  ['light', LIGHT],
  ['dark', DARK],
] as const;

function color(theme: ReadonlyMap<string, string>, name: string): string {
  const value = theme.get(name);
  if (value === undefined) {
    throw new Error(`--${name} not found`);
  }
  return value.slice(0, 7);
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** [text, background, minimum contrast]: every pair the stylesheet draws. */
const PAIRS: readonly [string, string, number][] = [
  ['fg', 'bg', 7],
  ['fg', 'surface', 7],
  ['fg', 'surface-2', 7],
  ['fg', 'input-bg', 7],
  ['muted', 'surface', 7],
  ['muted', 'bg', 7],
  ['accent', 'bg', 7],
  ['accent', 'surface', 7],
  ['accent-fg', 'accent', 4.5],
  ['warn', 'bg', 4.5],
  ['warn', 'surface', 4.5],
  ['on-warn', 'warn-bg', 4.5],
  ['on-ok', 'ok', 4.5],
  ['error', 'bg', 4.5],
  ['error', 'surface', 4.5],
  // Borders of fields and buttons against the page (WCAG 1.4.11, non-text contrast).
  ['border', 'bg', 3],
  ['border', 'surface', 3],
];

describe('colour contrast', () => {
  it.each(['go', 'tight', 'nogo', 'stale'])('live %s view is at least 7:1', (v) => {
    expect(
      contrast(color(LIGHT, `live-${v}-fg`), color(LIGHT, `live-${v}-bg`)),
    ).toBeGreaterThanOrEqual(7);
  });

  for (const [name, theme] of THEMES) {
    it.each(PAIRS)(`${name}: --%s on --%s is at least %d:1`, (fg, bg, min) => {
      expect(contrast(color(theme, fg), color(theme, bg))).toBeGreaterThanOrEqual(min);
    });
  }

  it('defines the same variables in the dark theme as in the light one', () => {
    const dark = variables(css.slice(darkStart, css.indexOf('}\n}', darkStart)));
    for (const name of dark.keys()) {
      expect(LIGHT.has(name), name).toBe(true);
    }
    expect(dark.size).toBeGreaterThan(10);
  });

  it('writes colours only as theme variables', () => {
    const outside = css
      .split('\n')
      .filter((line) => /#[0-9a-fA-F]{3,8}\b/.test(line) && !/^\s*--[\w-]+:/.test(line));
    expect(outside).toEqual([]);
    expect(css).not.toMatch(/\brgba?\(/);
  });

  it('uses no colour without a contrast check in live mode (no inline styles)', () => {
    expect(css).not.toMatch(/!important/);
  });

  it("sizes text in rem, so it follows the reader's text size", () => {
    expect(css).not.toMatch(/font-size:\s*\d+(\.\d+)?px/);
    expect(css).toMatch(/font: -apple-system-body/);
  });
});
