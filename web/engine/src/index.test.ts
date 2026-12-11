import { describe, expect, it } from 'vitest';
import { ENGINE_API_VERSION } from './index.ts';

describe('engine package', () => {
  it('exposes the contracts API version', () => {
    expect(ENGINE_API_VERSION).toBe(1);
  });
});
