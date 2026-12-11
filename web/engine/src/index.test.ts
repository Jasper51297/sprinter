import { describe, expect, it } from 'vitest';
import { ENGINE_API_VERSION, ENGINE_IMPLEMENTED } from './index.ts';

describe('engine package', () => {
  it('exposes the contracts API version', () => {
    expect(ENGINE_API_VERSION).toBe(1);
  });

  it('exports the real engine, not the stub', () => {
    expect(ENGINE_IMPLEMENTED).toBe(true);
  });
});
