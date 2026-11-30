import { describe, it, expect } from 'vitest';
import { serialOf } from '../WorkflowSelect';

describe('a claim Action runs serial~service on its unit (Bill, 2026-11-29)', () => {
  it('finds the serial of a claim or service Action', () => {
    expect(serialOf({ purpose: 'warranty_claim', refs: { links: { serial: [{ id: 7 }] } } })).toEqual({ model: 'serial', id: 7 });
  });
  it('offers nothing on another Action', () => {
    expect(serialOf({ purpose: 'general', refs: { links: { serial: [{ id: 7 }] } } })).toBeNull();
    expect(serialOf({ purpose: 'warranty_claim', refs: {} })).toBeNull();
  });
});
