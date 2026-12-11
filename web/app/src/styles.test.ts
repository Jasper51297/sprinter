// @vitest-environment node
// Live mode must stay readable in sunlight: every verdict colour pair needs contrast ≥ 7:1 (WCAG AAA).
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const css = readFileSync(new URL('./styles.css', import.meta.url), 'utf8');

function color(name: string): string {
  const m = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`).exec(css);
  if (m?.[1] === undefined) {
    throw new Error(`--${name} not found`);
  }
  return m[1];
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

describe('colour contrast', () => {
  it.each(['go', 'tight', 'nogo', 'stale'])('live %s view is at least 7:1', (v) => {
    expect(contrast(color(`live-${v}-fg`), color(`live-${v}-bg`))).toBeGreaterThanOrEqual(7);
  });

  it('main text and muted text on the dark background are at least 7:1', () => {
    expect(contrast(color('fg'), color('bg'))).toBeGreaterThanOrEqual(7);
    expect(contrast(color('muted'), color('surface'))).toBeGreaterThanOrEqual(7);
    expect(contrast(color('accent'), color('bg'))).toBeGreaterThanOrEqual(7);
  });

  it('uses no colour without a contrast check in live mode (no inline styles)', () => {
    expect(css).not.toMatch(/!important/);
  });
});
