import { describe, it, expect } from 'vitest';
import { inviteOffered, serialOf } from '../WorkflowSelect';

describe('a claim Action runs serial~service on its unit (Bill, 2026-11-29)', () => {
  it('finds the serial of a claim or service Action', () => {
    expect(serialOf({ purpose: 'warranty-claim', refs: { links: { serial: [{ id: 7 }] } } })).toEqual({ model: 'serial', id: 7 });
  });
  it('offers nothing on another Action', () => {
    expect(serialOf({ purpose: 'general', refs: { links: { serial: [{ id: 7 }] } } })).toBeNull();
    expect(serialOf({ purpose: 'warranty-claim', refs: {} })).toBeNull();
  });
});

describe("Invite is offered to an admin on a contact with an email (Bill, 2026-12-25, Q649)", () => {
  const pat = { id: 9, email: 'pat@example.com', role: 'sales' };
  it('offers it to an admin and to a superuser', () => {
    expect(inviteOffered(pat, { role: 'admin' })).toBe(true);
    expect(inviteOffered(pat, { role: 'support', is_superuser: true })).toBe(true);
  });
  it('offers it to no other role, and not without an email', () => {
    for (const role of ['sales', 'accounting', 'support', 'agent', 'rep', 'customer']) {
      expect(inviteOffered(pat, { role })).toBe(false);
    }
    expect(inviteOffered(pat, null)).toBe(false);
    expect(inviteOffered({ id: 9, role: 'sales' }, { role: 'admin' })).toBe(false);
  });
});
