/**
 * `make verify` entry point. Prints a terse pass/fail summary and exits non-zero on failure.
 * Phase 2 wires in the golden, negative and baseline runners.
 */
import { summary } from './index.ts';

console.log(summary());
